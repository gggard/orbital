"""What the console shows about deploys (issue #399), through the real API
and reconciler on the in-memory cluster (tests/test_reconciler_model.py),
on SQLite and PostgreSQL:

- each build's trigger (and who asked, for a person's), its commit's
  subject and author as the fetch step reported them (scripts.FETCH_SH),
  made safe;
- each app's deployed build, commit and time, which a failed build or a
  restart leaves alone and a rollback moves;
- the git poll's last error.

The webhook's last delivery is tested in tests/test_webhooks.py."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta

import pytest
from fake_k8s import DEFAULT_FETCH_REPORT
from test_reconciler_model import CURRENT, _replay, backend, model_env  # noqa: F401

from orbital.gitutil import GitError
from orbital.k8s import reconciler as rec
from orbital.k8s.scripts import FETCH_SH

FIRST, SECOND, THIRD = "a" * 40, "a" * 39 + "b", "a" * 39 + "c"
ME = "dev@localhost"  # the user when authentication is off


def _run(m, app, *, ok=True):
    """Build the app's pending deploy, then deploy and run it."""
    m.tick()  # build started
    m.build_finishes(pick=0, ok=ok)
    m.tick()  # deploying (or build_failed)
    if ok:
        m.rollouts_become_ready()
        m.tick()  # running
    m.check_all()
    return m.api.get(f"/api/v1/apps/{app}").json()


def _builds(m, app):
    return m.api.get(f"/api/v1/apps/{app}/builds").json()


def _row(app_id):
    from orbital import db
    from orbital.models import App

    with db.session_scope() as s:
        app = s.get(App, app_id)
        s.expunge(app)
    return app


def _set_row(app_id, **fields):
    from orbital import db
    from orbital.models import App

    with db.session_scope(write=True) as s:
        app = s.get(App, app_id)
        for name, value in fields.items():
            setattr(app, name, value)


def _streamlit(m, slug="alpha"):
    return m.create(slug=slug, static=False, branch="main", secrets=False)


# -- triggers --------------------------------------------------------------------------


def test_each_build_records_what_triggered_it(backend):  # noqa: F811
    m = _replay()
    app = _streamlit(m)
    assert _row(app).deploy_trigger == "create"
    _run(m, app)
    assert _row(app).deploy_trigger is None, "consumed by the build it started"

    assert m.api.post(f"/api/v1/apps/{app}/deploy").status_code == 202
    _run(m, app)
    r = m.api.post(f"/api/v1/apps/{app}/deploy", json={"commit": THIRD})
    assert r.status_code == 202
    _run(m, app)
    # a settings change rebuilds the pinned commit
    assert m.api.patch(f"/api/v1/apps/{app}", json={"main_file": "other.py"}).status_code == 200
    _run(m, app)
    # another branch (it unpins), then another repository
    assert m.api.patch(f"/api/v1/apps/{app}", json={"branch": "release"}).status_code == 200
    _run(m, app)
    r = m.api.patch(f"/api/v1/apps/{app}", json={"repo_url": "https://github.com/x/moved"})
    assert r.status_code == 200
    _run(m, app)

    hook = m.api.get(f"/api/v1/apps/{app}").json()["webhook_path"]
    CURRENT["heads"]["release"] = SECOND
    payload = {"ref": "refs/heads/release", "after": SECOND}
    assert m.api.post(hook, json=payload, headers={"X-GitHub-Event": "push"}).status_code == 202
    _run(m, app)

    assert m.api.patch(f"/api/v1/apps/{app}", json={"poll_enabled": True}).status_code == 200
    CURRENT["heads"]["release"] = THIRD
    m.tick()  # the poll finds the new commit
    assert _row(app).deploy_trigger == "poll"
    _run(m, app)

    builds = _builds(m, app)
    assert [(b["trigger"], b["requested_by"]) for b in builds] == [
        ("create", ME),
        ("manual", ME),
        ("manual", ME),
        ("settings", ME),
        ("repo_change", ME),
        ("repo_change", ME),
        ("webhook", None),
        ("poll", None),
    ]
    assert [b["commit_sha"] for b in builds][-3:] == ["b" * 40, SECOND, THIRD]


def test_a_rollback_builds_nothing_and_a_later_rebuild_says_why(backend):  # noqa: F811
    m = _replay()
    app = _streamlit(m)
    _run(m, app)
    first = _builds(m, app)[0]
    assert m.api.post(f"/api/v1/apps/{app}/deploy").status_code == 202
    _run(m, app)
    r = m.api.post(f"/api/v1/apps/{app}/rollback", json={"build_id": first["id"]})
    assert r.status_code == 202
    m.tick()
    m.rollouts_become_ready()
    m.tick()
    assert len(_builds(m, app)) == 2, "no build, so no trigger to record"
    assert _row(app).deploy_trigger is None
    # the rebuild of a rolled-back (pinned) app: what queued it
    assert m.api.patch(f"/api/v1/apps/{app}", json={"main_file": "x.py"}).status_code == 200
    _run(m, app)
    rebuilt = _builds(m, app)[-1]
    assert (rebuilt["trigger"], rebuilt["commit_sha"]) == ("settings", FIRST)


def test_a_build_that_cannot_start_clears_the_trigger(backend):  # noqa: F811
    m = _replay()
    app = m.create(slug="alpha", static=False, branch="broken", secrets=False)
    m.tick()  # the branch can't be resolved
    out = m.api.get(f"/api/v1/apps/{app}").json()
    assert out["state"] == "build_failed"
    assert _row(app).deploy_trigger is None
    assert _builds(m, app) == []


def test_a_build_waiting_for_its_base_image_clears_the_trigger(backend, monkeypatch):  # noqa: F811
    from orbital.k8s import digests

    def not_ready(*args):
        raise digests.BaseImageNotReady("the base image is still being built")

    monkeypatch.setattr(rec.digests, "base_image", not_ready)
    m = _replay()
    app = _streamlit(m)
    m.tick()
    assert m.api.get(f"/api/v1/apps/{app}").json()["state"] == "build_failed"
    assert _row(app).deploy_trigger is None
    assert _builds(m, app) == []


# -- the commit's message and author ------------------------------------------------------


def test_a_build_records_its_commits_message_and_author(backend):  # noqa: F811
    m = _replay()
    app = _streamlit(m)
    m.tick()
    assert _builds(m, app)[0]["commit_message"] is None, "unknown while it builds"
    m.build_finishes(pick=0, ok=True)
    m.tick()
    build = _builds(m, app)[0]
    assert (build["commit_author"], build["commit_message"]) == (
        "Ada Lovelace",
        "Add the forecast page",
    )


def test_a_failed_build_records_them_too(backend):  # noqa: F811
    m = _replay()
    m.cluster.fetch_report = "Grace Hopper\nBreak the build\n"
    app = _streamlit(m)
    assert _run(m, app, ok=False)["state"] == "build_failed"
    build = _builds(m, app)[0]
    assert (build["phase"], build["commit_author"], build["commit_message"]) == (
        "failed",
        "Grace Hopper",
        "Break the build",
    )


def test_without_a_fetch_report_they_stay_unknown(backend):  # noqa: F811
    m = _replay()
    m.cluster.fetch_report = None
    app = _streamlit(m)
    _run(m, app)
    build = _builds(m, app)[0]
    assert (build["commit_author"], build["commit_message"]) == (None, None)


LONG = "x" * 10_000


@pytest.mark.parametrize(
    ("report", "author", "message"),
    [
        (DEFAULT_FETCH_REPORT, "Ada Lovelace", "Add the forecast page"),
        ("Ada\nFix C:\\new\\temp and \\n escapes\n", "Ada", "Fix C:\\new\\temp and \\n escapes"),
        ("Ada\r\nFix it\r\n", "Ada", "Fix it"),
        # terminal escapes, bells and NULs: never printed raw in a console
        ("\x1b[31mMallory\x07\nred\x1b[0m\x00alert\n", "[31mMallory", "red [0m alert"),
        # what str.splitlines() would split on (AGENTS.md): one line each
        ("A\x1cB\nsub\x1dject\x1e\x85 end\u2028more\n", "A B", "sub ject end more"),
        ("Ünïcødé ✓\n修复 bug 🚀\n", "Ünïcødé ✓", "修复 bug 🚀"),
        ("  spaced   out  \n  many    spaces  \n", "spaced out", "many spaces"),
        ("Ada\nfirst line\nsecond line\n", "Ada", "first line"),
        (LONG + "\n" + LONG + "\n", "x" * 255, "x" * 500),
        ("Ada\n", "Ada", None),
        ("Ada", "Ada", None),
        ("\nno author\n", None, "no author"),
        ("\n\n", None, None),
        ("\x00\x01\n\x02\n", None, None),
        # a URL with a password in it: redacted
        ("Eve\nUse https://eve:hunter2hunter2@git.example.com/x.git\n", "Eve",
         "Use https://eve:[redacted]@git.example.com/x.git"),
    ],
)  # fmt: skip
def test_hostile_commit_text_is_made_safe(report, author, message, monkeypatch):
    from orbital.models import App, Build

    monkeypatch.setattr(rec, "_fetch_report", lambda build_id, settings: report)
    build = Build(id="b1")
    rec.Reconciler()._read_commit(build, App(slug="a", repo_url="https://h/x"))
    assert (build.commit_author, build.commit_message) == (author, message)


def test_the_apps_git_credential_never_reaches_a_build(monkeypatch):
    from orbital import crypto
    from orbital.config import get_settings
    from orbital.models import App, Build, GitCredential, GitCredentialKind, GitCredentialScope

    token = "ghp_" + "s3cr3t" * 6
    cred = GitCredential(name="c", kind=GitCredentialKind.https_token,
                         scope=GitCredentialScope.platform, host="github.com",
                         secret=crypto.encrypt(token, get_settings()), created_by="x")  # fmt: skip
    app = App(slug="a", repo_url="https://github.com/x/y", git_credential=cred)
    report = f"{token}\nRotate {token} (oops)\n"
    monkeypatch.setattr(rec, "_fetch_report", lambda build_id, settings: report)
    build = Build(id="b1")
    rec.Reconciler()._read_commit(build, app)
    assert (build.commit_author, build.commit_message) == ("[redacted]", "Rotate [redacted] (oops)")
    # cut after redaction: no partial token survives a cut
    long = f"Ada\n{'x' * 490}{token}\n"
    monkeypatch.setattr(rec, "_fetch_report", lambda build_id, settings: long)
    rec.Reconciler()._read_commit(build, app)
    assert token[:4] not in build.commit_message
    assert build.commit_message == "x" * 490 + "[redacted]"


def test_only_the_fetch_containers_report_is_read(backend):  # noqa: F811
    """Not another container's message (BuildKit's is the digest), and only
    a terminated container's."""
    from types import SimpleNamespace as NS

    def pod(*statuses):
        return NS(status=NS(init_container_statuses=list(statuses)))

    def status(name, message, terminated=True):
        state = NS(terminated=NS(message=message) if terminated else None)
        return NS(name=name, state=state)

    pods = [pod(status("detect", "nope")), pod(status("fetch", "x", terminated=False)),
            NS(status=None), pod(status("fetch", "")), pod(status("fetch", "Ada\nhi"))]  # fmt: skip

    class Core:
        def list_namespaced_pod(self, namespace, label_selector):
            assert label_selector == "app.orbital.io/build-id=b1"
            assert namespace == m.settings.builds_namespace
            return NS(items=pods)

    m = _replay()
    from orbital.k8s import client

    original = client.core
    client.core = lambda: Core()
    try:
        assert rec._fetch_report("b1", m.settings) == "Ada\nhi"
        pods[:] = pods[:-1]
        assert rec._fetch_report("b1", m.settings) is None
    finally:
        client.core = original


# -- the fetch script's report, under dash and busybox ---------------------------------------


def _report_part() -> str:
    """FETCH_SH's lines that report the commit, run in a checked-out repo."""
    start = FETCH_SH.index("# The commit's author")
    return "set -eu\n" + FETCH_SH[start:]


SHELLS = [s for s in ("dash", "sh", "busybox") if subprocess.run(
    ["which", s], capture_output=True).returncode == 0]  # fmt: skip


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize(
    ("name", "subject"),
    [
        ("Ada Lovelace", "Add the forecast page"),
        ("O'Brien \\n", "Fix C:\\new\\temp, \\c and %s %n"),
        ("Ünïcødé", "-n -e starts like an option"),
        ("Ada", "x" * 5000),
    ],
)
def test_the_fetch_script_reports_author_and_subject(tmp_path, shell, name, subject):
    repo = tmp_path / "src"
    repo.mkdir()
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"}
    git = ["git", "-C", str(repo)]
    subprocess.run([*git, "init", "-q"], check=True, env=env)
    message = f"{subject}\n\nThe body is not reported.\nSigned-off-by: x <x@example.com>\n"
    subprocess.run(
        [*git, "-c", f"user.name={name}", "-c", "user.email=secret@example.com",
         "commit", "-q", "--allow-empty", "-m", message],
        check=True, env=env,
    )  # fmt: skip
    script = tmp_path / "report.sh"
    script.write_text(_report_part())
    out = tmp_path / "termination-log"
    cmd = [shell, "sh", str(script)] if shell == "busybox" else [shell, str(script)]
    result = subprocess.run(cmd, cwd=repo, capture_output=True, text=True,
                            env={**env, "TERMINATION_LOG": str(out)})  # fmt: skip
    assert result.returncode == 0, result.stderr
    raw = out.read_bytes()
    assert len(raw) <= 2048
    assert b"secret@example.com" not in raw, "never the email"
    text = raw.decode("utf-8", errors="replace")
    reported_name, _, rest = text.partition("\n")
    assert reported_name == name
    reported = rest.split("\n")[0]
    assert subject.startswith(reported)
    assert reported == subject[: len(reported)]
    if len(subject) < 1000:
        assert text == f"{name}\n{subject}\n"


def test_the_fetch_script_does_not_fail_without_a_termination_log(tmp_path):
    repo = tmp_path / "src"
    repo.mkdir()
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True, env=env)
    script = tmp_path / "report.sh"
    script.write_text(_report_part())
    unwritable = tmp_path / "missing-dir" / "log"
    result = subprocess.run(["sh", str(script)], cwd=repo, capture_output=True, text=True,
                            env={**env, "TERMINATION_LOG": str(unwritable)})  # fmt: skip
    assert result.returncode == 0, result.stderr  # no commit, no file: still fine


# -- what's deployed ------------------------------------------------------------------------


def _deployed(m, app):
    out = m.api.get(f"/api/v1/apps/{app}").json()
    return out["deployed_build_id"], out["current_commit"], out["deployed_at"]


def test_the_app_says_what_it_runs_and_since_when(backend):  # noqa: F811
    m = _replay()
    app = _streamlit(m)
    assert _deployed(m, app) == (None, None, None)
    m.tick()
    assert _deployed(m, app) == (None, None, None), "building: nothing deployed yet"
    m.build_finishes(pick=0, ok=True)
    m.tick()
    first = _builds(m, app)[0]
    build_id, commit, at = _deployed(m, app)
    assert (build_id, commit) == (first["id"], FIRST)
    assert at == first["finished_at"], "deployed when its build finished"

    # a restart runs the same image: still the same deploy
    m.rollouts_become_ready()
    m.tick()
    assert m.api.post(f"/api/v1/apps/{app}/reboot").status_code == 202
    m.tick()
    m.rollouts_become_ready()
    m.tick()
    assert m.api.put(f"/api/v1/apps/{app}/secrets", json={"secrets_toml": 'K = "1"'}).status_code
    m.tick()
    m.rollouts_become_ready()
    m.tick()
    assert _deployed(m, app) == (first["id"], FIRST, at)

    # a failed build doesn't change what serves
    CURRENT["heads"]["main"] = SECOND
    assert m.api.post(f"/api/v1/apps/{app}/deploy").status_code == 202
    out = _run(m, app, ok=False)
    assert out["state"] == "build_failed"
    assert out["current_build_id"] != first["id"]
    assert _deployed(m, app) == (first["id"], FIRST, at)

    # while the next one builds, neither
    assert m.api.post(f"/api/v1/apps/{app}/deploy").status_code == 202
    m.tick()
    assert _deployed(m, app) == (first["id"], FIRST, at)
    m.build_finishes(pick=0, ok=True)
    m.tick()
    third = _builds(m, app)[2]
    build_id, commit, later = _deployed(m, app)
    assert (build_id, commit, later) == (third["id"], SECOND, third["finished_at"])
    assert later > at
    m.rollouts_become_ready()
    m.tick()

    # a rollback: the earlier build, from when it was applied
    before = datetime.now(UTC)
    r = m.api.post(f"/api/v1/apps/{app}/rollback", json={"build_id": first["id"]})
    assert r.status_code == 202
    assert _deployed(m, app)[0] == third["id"], "until the reconciler applies it"
    m.tick()
    build_id, commit, rolled = _deployed(m, app)
    assert (build_id, commit) == (first["id"], FIRST)
    assert before <= datetime.fromisoformat(rolled) <= datetime.now(UTC)

    # the console's overview carries them too
    rows = m.api.get("/api/v1/admin/overview").json()["apps"]
    row = next(a for a in rows if a["id"] == app)
    assert (row["deployed_build_id"], row["current_commit"], row["deployed_at"]) == (
        first["id"],
        FIRST,
        rolled,
    )
    listed = next(a for a in m.api.get("/api/v1/apps").json() if a["id"] == app)
    assert listed["current_commit"] == FIRST


def test_a_failed_rollout_still_names_what_was_deployed(backend):  # noqa: F811
    m = _replay()
    app = _streamlit(m)
    m.cluster.crashing.add(app)
    m.tick()
    m.build_finishes(pick=0, ok=True)
    m.tick()
    m.tick()
    out = m.api.get(f"/api/v1/apps/{app}").json()
    assert out["state"] == "deploy_failed"
    assert out["deployed_build_id"] == _builds(m, app)[0]["id"]


def test_deleting_an_app_with_its_records(backend):  # noqa: F811
    """No foreign keys to trip over (PostgreSQL enforces them)."""
    m = _replay()
    app = _streamlit(m)
    _run(m, app)
    hook = m.api.get(f"/api/v1/apps/{app}").json()["webhook_path"]
    m.api.post(hook, json={"ref": "refs/heads/dev", "after": SECOND})
    assert m.api.delete(f"/api/v1/apps/{app}").status_code == 202
    for _ in range(3):
        m.tick()
    assert m.api.get(f"/api/v1/apps/{app}").status_code == 404


# -- the git poll ------------------------------------------------------------------------------


def test_the_polls_last_error_is_shown_until_a_poll_works(backend, monkeypatch):  # noqa: F811
    m = _replay()
    app = _streamlit(m)
    _run(m, app)
    assert m.api.patch(f"/api/v1/apps/{app}", json={"poll_enabled": True}).status_code == 200
    assert m.api.get(f"/api/v1/apps/{app}").json()["last_poll_error"] is None

    def unreachable(repo_url, branch):
        raise GitError("fatal: unable to access 'https://bob:hunter2hunter2@github.com/x/y/'")

    monkeypatch.setattr(rec, "resolve_branch_head", unreachable)
    m.tick()
    out = m.api.get(f"/api/v1/apps/{app}").json()
    assert out["last_polled_at"] is not None
    assert out["last_poll_error"] == (
        "fatal: unable to access 'https://bob:[redacted]@github.com/x/y/'"
    )
    assert out["pending_action"] == "none"

    monkeypatch.setattr(rec, "resolve_branch_head", lambda repo_url, branch: FIRST)
    _set_row(app, last_polled_at=datetime.now(UTC) - timedelta(days=1))
    m.tick()
    out = m.api.get(f"/api/v1/apps/{app}").json()
    assert out["last_poll_error"] is None
    assert out["pending_action"] == "none", "the same commit: nothing to deploy"
