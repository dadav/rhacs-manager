"""Migration 035 (responsibility rules, ADR 0013) on a disposable PostgreSQL database.

The database is created and dropped by the test (explicit APP_DB_URL); no existing
database is touched. Skipped when no PostgreSQL is reachable at
RESPONSIBILITY_TEST_PG_URL (default: the local dev server). A skip is not proof
that the migration works.
"""

import os
import subprocess
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

PG_URL = os.environ.get("RESPONSIBILITY_TEST_PG_URL", "postgresql+asyncpg://postgres@localhost/rhacs_manager")
BACKEND_DIR = Path(__file__).parents[1]


def _alembic(app_db_url: str, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "APP_DB_URL": app_db_url}
    return subprocess.run(
        ["uv", "run", "alembic", *args], cwd=BACKEND_DIR, env=env, capture_output=True, text=True, timeout=180
    )


def _alembic_ok(app_db_url: str, *args: str) -> None:
    result = _alembic(app_db_url, *args)
    assert result.returncode == 0, result.stderr[-2000:]


@pytest.fixture
async def app_db_at_034():
    admin_engine = create_async_engine(PG_URL, poolclass=NullPool, connect_args={"timeout": 3})
    try:
        admin_conn = await admin_engine.connect()
    except Exception as exc:  # noqa: BLE001 - any connection problem means "no test database"
        await admin_engine.dispose()
        pytest.skip(f"PostgreSQL not reachable at {PG_URL}: {exc}")
    name = f"responsibility_app_{uuid.uuid4().hex[:12]}"
    await admin_conn.execution_options(isolation_level="AUTOCOMMIT")
    await admin_conn.execute(text(f"CREATE DATABASE {name}"))
    url = PG_URL.rsplit("/", 1)[0] + f"/{name}"
    try:
        _alembic_ok(url, "upgrade", "034")
        yield url
    finally:
        await admin_conn.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        await admin_conn.close()
        await admin_engine.dispose()


async def _execute(url: str, sql: str, params: dict | None = None):
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params or {})
            return result.all() if result.returns_rows else None
    finally:
        await engine.dispose()


async def _insert_remediation(url: str, *, key: str | None = None, cve_id: str = "CVE-2024-0001") -> None:
    columns = "id, cve_id, namespace, cluster_name, status, created_by, created_at, updated_at"
    values = ":id, :cve_id, 'payments', 'cluster-a', 'open', 'u1', now(), now()"
    if key is not None:
        columns += ", responsibility_key"
        values += ", :key"
    await _execute(
        url,
        f"INSERT INTO remediations ({columns}) VALUES ({values})",
        {"id": uuid.uuid4(), "cve_id": cve_id, "key": key},
    )


async def _insert_rule(url: str) -> uuid.UUID:
    rule_id = uuid.uuid4()
    await _execute(
        url,
        "INSERT INTO responsibility_rules "
        "(id, cluster_name, namespace, deployment_id, deployment_name, repositories, version, created_by, "
        "created_at, updated_at) VALUES (:id, 'cluster-a', 'payments', 'dep-1', 'grafana', "
        "CAST(:repos AS jsonb), 1, 'u1', now(), now())",
        {"id": rule_id, "repos": '["registry:5000/team/grafana"]'},
    )
    return rule_id


async def test_upgrade_keeps_legacy_rows_and_downgrade_is_blocked_until_cleanup(app_db_at_034):
    url = app_db_at_034
    await _execute(
        url,
        "INSERT INTO users (id, username, email, role, onboarding_completed, created_at) "
        "VALUES ('u1', 'u1', 'u1@example.com', 'team_member', true, now())",
    )
    await _insert_remediation(url)

    _alembic_ok(url, "upgrade", "head")

    # The legacy row gets the namespace key through the server default; nothing is rewritten.
    rows = await _execute(url, "SELECT responsibility_key, status FROM remediations")
    assert rows == [("namespace", "open")]

    # Namespace and platform workflows for the same pair coexist; the same key stays unique.
    rule_id = await _insert_rule(url)
    await _insert_remediation(url, key=f"rule:{rule_id}")
    with pytest.raises(IntegrityError):
        await _insert_remediation(url, key=f"rule:{rule_id}")

    # Rules, rule keys and several rows per pair each block the downgrade before any change.
    blocked = _alembic(url, "downgrade", "034")
    assert blocked.returncode != 0
    assert "Downgrade of 035 refused" in blocked.stderr
    assert await _execute(url, "SELECT count(*) FROM responsibility_rules") == [(1,)]
    assert await _execute(url, "SELECT count(*) FROM remediations") == [(2,)]

    await _execute(url, "DELETE FROM responsibility_rules")
    assert _alembic(url, "downgrade", "034").returncode != 0
    assert await _execute(url, "SELECT count(*) FROM remediations") == [(2,)]

    await _execute(url, "DELETE FROM remediations WHERE responsibility_key <> 'namespace'")
    _alembic_ok(url, "downgrade", "034")
    columns = await _execute(
        url,
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'remediations' AND column_name = 'responsibility_key'",
    )
    assert columns == []
    assert await _execute(url, "SELECT count(*) FROM remediations") == [(1,)]
    assert await _execute(url, "SELECT to_regclass('responsibility_rules') IS NULL") == [(True,)]
