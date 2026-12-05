"""Shared fixtures for the whole test suite."""

import pytest
from cryptography.fernet import Fernet


@pytest.fixture(autouse=True)
def _secrets_encryption_key(monkeypatch):
    """Settings() refuses to construct without ORBITAL_SECRETS_ENCRYPTION_KEY
    (see config.py). Tests don't exercise key provisioning itself, so supply
    a valid one everywhere by default rather than touching every fixture
    that builds a Settings/TestClient.
    """
    monkeypatch.setenv("ORBITAL_SECRETS_ENCRYPTION_KEY", Fernet.generate_key().decode())


@pytest.fixture(autouse=True)
def _reset_rate_limiters():
    """orbital.ratelimit's limiters are module-level singletons that live for
    the whole process (the FastAPI `app` is only constructed once and
    imported repeatedly across test modules), so hits from one test would
    otherwise accumulate and eventually 429 unrelated tests that happen to
    exercise /api/auth/login, /api/auth/callback, or the webhook endpoint.
    Reset before every test for isolation; tests that want to exercise the
    limiter itself set a low limit and make the calls within a single test.
    """
    from orbital.ratelimit import login_limiter, repo_inspect_limiter, webhook_limiter

    login_limiter.reset()
    webhook_limiter.reset()
    repo_inspect_limiter.reset()


# -- PostgreSQL -------------------------------------------------------------------------
# Tests that need PostgreSQL take `postgres_url`: a fresh, empty database per
# test on the server ORBITAL_TEST_POSTGRES_URL points at (a URL to any
# database on it, with rights to create databases). Skipped without it; CI
# sets it and ORBITAL_REQUIRE_POSTGRES=1, so there they can't silently skip.


def _postgres_admin_url():
    import os

    url = os.environ.get("ORBITAL_TEST_POSTGRES_URL")
    if url:
        return url
    if os.environ.get("ORBITAL_REQUIRE_POSTGRES") == "1":
        pytest.fail("ORBITAL_TEST_POSTGRES_URL is required (ORBITAL_REQUIRE_POSTGRES=1)")
    pytest.skip("ORBITAL_TEST_POSTGRES_URL not set (no PostgreSQL)")


@pytest.fixture
def postgres_databases():
    """Creates fresh databases on demand (returns their URLs); drops them after."""
    import uuid

    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    admin_url = _postgres_admin_url()
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    names: list[str] = []

    def new_database() -> str:
        name = f"orbital_test_{uuid.uuid4().hex[:12]}"
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
        names.append(name)
        return make_url(admin_url).set(database=name).render_as_string(hide_password=False)

    yield new_database
    from orbital import db

    if db._engine is not None and db._engine.url.database in names:
        db._engine.dispose()
    with admin.connect() as conn:
        for name in names:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture
def postgres_url(postgres_databases):
    """A fresh, empty PostgreSQL database."""
    return postgres_databases()
