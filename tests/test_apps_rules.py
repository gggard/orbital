"""The app API's rules, one by one (orbital.api.apps): limits at exactly
their value, what each refusal says, and what an app's JSON carries. Found
by mutation testing (docs/DEVELOPMENT.md, "Mutation testing"): the API
tests went through these with typical values and checked status codes."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi import HTTPException

from orbital.api import apps
from orbital.api.security import User
from orbital.config import Settings
from orbital.models import App, AppState, AppType, PendingAction, ScanResult, ScanStatus
from orbital.schemas import AppUpdate

OWNER = User("o@x", ["data-team"], "creator")


def _refusal(call) -> tuple[int, str]:
    with pytest.raises(HTTPException) as caught:
        call()
    return caught.value.status_code, caught.value.detail


def _app(**fields) -> App:
    now = datetime(2026, 12, 1, tzinfo=UTC)
    values = {
        "slug": "sales",
        "app_type": AppType.streamlit,
        "state": AppState.running,
        "main_file": "app.py",
        "python_version": "3.12",
        "branch": "main",
        "output_dir": ".",
        "public": True,
        "hibernate_enabled": True,
        "poll_enabled": False,
        "pending_action": PendingAction.none,
        "secrets_dirty": False,
        "last_active_at": now,
        "created_at": now,
        "updated_at": now,
        **fields,
    }
    return App(id="0123456789ab", repo_url="https://h/r", owner_groups=["data-team"],
               allowed_groups=[], tags=[], webhook_token="t", **values)  # fmt: skip


def test_tags_up_to_their_limits():
    assert apps._normalize_tags(["t" * apps.MAX_TAG_LENGTH]) == ["t" * apps.MAX_TAG_LENGTH]
    assert _refusal(lambda: apps._normalize_tags(["t" * (apps.MAX_TAG_LENGTH + 1)])) == (
        422, f"tag {'t' * 41!r} exceeds 40 characters")  # fmt: skip
    many = [f"tag{i}" for i in range(apps.MAX_TAGS)]
    assert apps._normalize_tags(many) == many
    assert _refusal(lambda: apps._normalize_tags([*many, "one-more"])) == (
        422, "at most 20 tags allowed per app")  # fmt: skip


def test_tags_compare_in_lower_case():
    # (upper-casing would also merge "Straße" and "STRASSE": ß -> SS)
    assert apps._normalize_tags(["ML", "ml", "Straße", "STRASSE"]) == ["ML", "Straße", "STRASSE"]


def test_poll_interval_and_hibernation_timeout_limits():
    settings = Settings()
    minimum = settings.git_poll_min_interval_seconds
    apps._validate_poll_interval(minimum, settings)  # the minimum itself is fine
    assert _refusal(lambda: apps._validate_poll_interval(minimum - 1, settings)) == (
        422, f"poll_interval_seconds must be >= {minimum} (platform minimum)")  # fmt: skip
    maximum = settings.hibernation_max_timeout_seconds
    apps._validate_hibernate_timeout(maximum, settings)
    assert _refusal(lambda: apps._validate_hibernate_timeout(maximum + 1, settings)) == (
        422, f"hibernate_after_seconds must be <= {maximum} (platform maximum)")  # fmt: skip


def test_invalid_secrets_say_where():
    status, detail = _refusal(lambda: apps._validate_toml("[db\n"))
    assert status == 422 and detail.startswith("invalid TOML: ")


def test_a_rebuild_only_when_a_build_input_changes():
    settings = Settings()
    app = _app()
    assert apps._apply_rebuild_fields(app, AppUpdate(branch="main", main_file="app.py"),
                                      settings) is False  # fmt: skip
    assert apps._apply_rebuild_fields(app, AppUpdate(branch="dev"), settings) is True
    assert app.branch == "dev"
    assert _refusal(lambda: apps._apply_rebuild_fields(
        app, AppUpdate(python_version="2.7"), settings)) == (
        422, "unsupported python version '2.7'")  # fmt: skip
    assert _refusal(lambda: apps._apply_rebuild_fields(
        app, AppUpdate(output_dir="dist"), settings)) == (
        422, "output_dir does not apply to streamlit apps")  # fmt: skip


def test_owner_groups_rules_say_why():
    app = _app()
    assert _refusal(lambda: apps._apply_owner_groups(app, [], OWNER)) == (
        422, "owner_groups cannot be empty (the app would become admins-only)")  # fmt: skip
    assert _refusal(lambda: apps._apply_owner_groups(app, ["other"], OWNER)) == (
        403, "owner_groups must keep at least one of your own groups "
        "(ask an admin to transfer ownership entirely)")  # fmt: skip
    apps._apply_owner_groups(app, ["data-team", "other"], OWNER)
    assert app.owner_groups == ["data-team", "other"]


def test_an_apps_json_carries_its_latest_scan_and_state():
    settings = Settings(apps_domain="apps.example.com")
    polled = datetime(2026, 12, 1, tzinfo=UTC)
    app = _app(error="build failed: pip", current_build_id="b1", last_polled_at=polled)
    counts = {f"{s}_count": 0 for s in ("critical", "high", "medium", "low", "unknown")}
    app.scan_results = [
        ScanResult(id=i, app_id=app.id, image="i", status=ScanStatus.succeeded,
                   created_at=polled, **counts)
        for i in ("s-old", "s-new")
    ]  # fmt: skip
    out = apps.to_app_out(app, settings)
    assert out.latest_scan is not None and out.latest_scan.id == "s-new"
    assert (out.error, out.current_build_id, out.last_polled_at) == (
        "build failed: pip", "b1", polled)  # fmt: skip
    assert out.url == "http://sales.apps.example.com"
    app.scan_results = []
    assert apps.to_app_out(app, settings).latest_scan is None


def test_a_scan_of_another_app_is_not_found(tmp_path):
    from orbital import db

    db.init_engine(f"sqlite:///{tmp_path}/t.db")
    with db.session_scope(write=True) as s:
        s.add(ScanResult(id="s1", app_id="aaaaaaaaaaaa", image="i"))
    with db.session_scope() as s:
        assert apps._get_scan(s, "aaaaaaaaaaaa", "s1").id == "s1"
        assert _refusal(lambda: apps._get_scan(s, "bbbbbbbbbbbb", "s1")) == (
            404, "scan not found")  # fmt: skip


def test_changes_lock_the_app_row_and_reads_dont():
    """Requests that change an app take its row lock (FOR UPDATE on
    PostgreSQL), so they and the reconciler's step on it run one after the
    other; reads don't wait (tests/test_concurrency.py races them)."""
    asked = []

    class _Session:
        def get(self, model, app_id, with_for_update=None):
            asked.append(with_for_update)
            return _app()

    admin = User("a@x", [], "admin")
    apps._visible(_Session(), "0123456789ab", admin)
    apps._managed(_Session(), "0123456789ab", admin)
    assert asked == [False, True]


def test_a_missing_or_departing_app_says_so():
    class _Session:
        def __init__(self, app):
            self.app = app

        def get(self, model, app_id, with_for_update=None):
            return self.app

    admin = User("a@x", [], "admin")
    assert _refusal(lambda: apps._get_app(_Session(None), "0123456789ab")) == (
        404, "app not found")  # fmt: skip
    leaving = _app(state=AppState.deleting)
    assert _refusal(lambda: apps._changeable(_Session(leaving), "0123456789ab", admin)) == (
        409, "app is being deleted")  # fmt: skip
