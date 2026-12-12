"""Repository inventory queries for bulk responsibility assignment, executed against a real PostgreSQL.

Builds throwaway ``deployments``/``deployments_containers`` tables from the minimal
StackRox schema in a private schema and rolls everything back. Skips when no database
is reachable (``STACKROX_TEST_DB_URL``).
"""

import os
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.services.responsibility_service import inventory_repositories
from app.stackrox import queries as sx

PG_URL = os.environ.get("STACKROX_TEST_DB_URL", "postgresql+asyncpg://postgres@localhost/rhacs_manager")
SCHEMA_SQL = (Path(__file__).parent / "fixtures" / "stackrox_min_schema.sql").read_text()
REPO = "registry:5000/obs/grafana"


async def _add_deployment(session: AsyncSession, name: str, namespace: str, images: list[str | None]) -> str:
    dep_id = uuid.uuid4()
    await session.execute(
        text("INSERT INTO deployments (id, name, namespace, clustername) VALUES (:id, :name, :ns, 'east')"),
        {"id": dep_id, "name": name, "ns": namespace},
    )
    for idx, image in enumerate(images):
        await session.execute(
            text(
                "INSERT INTO deployments_containers (deployments_id, idx, image_name_fullname) "
                "VALUES (:dep, :idx, :name)"
            ),
            {"dep": dep_id, "idx": idx, "name": image},
        )
    return str(dep_id)


@pytest.fixture
async def sx_session():
    engine = create_async_engine(PG_URL, poolclass=NullPool, connect_args={"timeout": 3})
    try:
        conn = await engine.connect()
    except Exception as exc:  # noqa: BLE001 - any connection problem means "no test database"
        await engine.dispose()
        pytest.skip(f"PostgreSQL not reachable at {PG_URL}: {exc}")
    schema = f"rr_test_{uuid.uuid4().hex[:12]}"
    trans = await conn.begin()
    try:
        await conn.execute(text(f"CREATE SCHEMA {schema}"))
        await conn.execute(text(f"SET LOCAL search_path TO {schema}"))
        for statement in SCHEMA_SQL.split(";"):
            if "CREATE TABLE" in statement:
                await conn.execute(text(statement))
        yield AsyncSession(bind=conn)
    finally:
        await trans.rollback()
        await conn.close()
        await engine.dispose()


async def test_repository_candidates_cover_all_deployments_without_limit(sx_session):
    expected = set()
    for index in range(sx.INVENTORY_SEARCH_LIMIT + 10):
        image = f"{REPO}:10.{index}" if index % 2 else f"{REPO}@sha256:{index:064d}"
        expected.add(await _add_deployment(sx_session, f"grafana-{index:03d}", f"ns-{index:03d}", [image, None]))
    sidecar = await _add_deployment(sx_session, "mixed", "ns-mixed", ["registry:5000/obs/sidecar:1", f"{REPO}:1"])
    expected.add(sidecar)
    agent = await _add_deployment(sx_session, "agent", "ns-agent", [f"{REPO}-agent:1"])
    await _add_deployment(sx_session, "lookalike", "ns-like", ["registry:5000/obs/grafanaXagent:1"])
    await _add_deployment(sx_session, "other-port", "ns-port", ["registry:5001/obs/grafana:1"])

    candidates = await sx.get_repository_inventory_candidates(sx_session, REPO)

    exact = {entry["deployment_id"] for entry in candidates if REPO in inventory_repositories(entry["image_names"])}
    assert exact == expected
    assert agent in {entry["deployment_id"] for entry in candidates}
    by_id = {entry["deployment_id"]: entry for entry in candidates}
    assert set(by_id[sidecar]["image_names"]) == {"registry:5000/obs/sidecar:1", f"{REPO}:1"}
    keys = [(e["cluster_name"], e["namespace"], e["deployment_name"], e["deployment_id"]) for e in candidates]
    assert keys == sorted(keys)


async def test_like_wildcards_in_repository_are_literal(sx_session):
    await _add_deployment(sx_session, "lookalike", "ns-like", ["registry:5000/obs/grafanaXagent:1"])
    assert await sx.get_repository_inventory_candidates(sx_session, "registry:5000/obs/grafana_agent") == []


async def test_image_name_search_groups_deployments_per_image(sx_session):
    first = await _add_deployment(sx_session, "a", "ns-a", [f"{REPO}:1"])
    second = await _add_deployment(sx_session, "b", "ns-b", [f"{REPO}:1", "registry:5000/obs/loki:2"])

    images = await sx.get_image_name_deployments(sx_session, "GRAFANA")

    assert images == {f"{REPO}:1": {first, second}}
