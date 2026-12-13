"""Deployment-specific findings for the Lightspeed impact analysis, against real PostgreSQL.

Proves ``get_deployment_cve_findings`` reads exactly one deployment: only its own
images, never a foreign deployment that shares an image or a namespace name on
another cluster, and nothing outside the caller's pairs. Two feeds reporting the
same component collapse into one row. Skips cleanly without a database
(STACKROX_TEST_DB_URL, default: the local dev app DB; nothing persists).
"""

import os
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.services.impact_analysis_service import build_impact_context
from app.stackrox import effective_scores
from app.stackrox import queries as sx

PG_URL = os.environ.get("STACKROX_TEST_DB_URL", "postgresql+asyncpg://postgres@localhost/rhacs_manager")
SCHEMA_SQL = (Path(__file__).parent / "fixtures" / "stackrox_min_schema.sql").read_text()

CVE = "CVE-2026-1000"
SCAN = datetime(2026, 11, 1, 8, 0)
RED_HAT = 7
DEBIAN = 4

# key: images_v2.id
IMAGES = {"api": "v2-api", "sidecar": "v2-sidecar", "shared": "v2-shared"}
# key: (deployment id, name, namespace, cluster, image keys)
DEPLOYMENTS = {
    "target": ("11111111-1111-1111-1111-111111111111", "payments-api", "payments", "cluster-a", ["api", "shared"]),
    "neighbour": ("22222222-2222-2222-2222-222222222222", "payments-worker", "payments", "cluster-a", ["sidecar"]),
    "twin": ("33333333-3333-3333-3333-333333333333", "payments-api", "payments", "cluster-b", ["shared"]),
}
# (image key, component, version, origin, fixed by)
FINDINGS = [
    ("api", "libfoo", "1.0", RED_HAT, "1.10"),
    ("api", "libfoo", "1.0", DEBIAN, "1.9"),
    ("shared", "openssl", "3.0.1", RED_HAT, "3.0.2"),
    ("sidecar", "zlib", "1.2", RED_HAT, ""),
]


async def _seed(session: AsyncSession) -> None:
    for key, v2_id in IMAGES.items():
        await session.execute(
            text(
                "INSERT INTO images_v2 (id, digest, name_fullname, scan_scantime, lastupdated, "
                "scanstats_componentcount) VALUES (:id, :digest, :name, :scanned, :scanned, 3)"
            ),
            {"id": v2_id, "digest": f"sha256:{key}", "name": f"registry.internal/{key}:1", "scanned": SCAN},
        )
    for dep_id, name, namespace, cluster, image_keys in DEPLOYMENTS.values():
        await session.execute(
            text("INSERT INTO deployments (id, name, namespace, clustername) VALUES (:id, :name, :ns, :cl)"),
            {"id": uuid.UUID(dep_id), "name": name, "ns": namespace, "cl": cluster},
        )
        for idx, key in enumerate(image_keys):
            await session.execute(
                text(
                    "INSERT INTO deployments_containers (deployments_id, idx, image_id, image_idv2, "
                    "image_name_fullname) VALUES (:dep, :idx, :digest, :v2, :name)"
                ),
                {
                    "dep": uuid.UUID(dep_id),
                    "idx": idx,
                    "digest": f"sha256:{key}",
                    "v2": IMAGES[key],
                    "name": f"registry.internal/{key}:1",
                },
            )
    for i, (image_key, component, version, origin, fixed_by) in enumerate(FINDINGS):
        comp_id = f"comp-{i}"
        await session.execute(
            text("INSERT INTO image_component_v2 (id, name, version, imageidv2) VALUES (:id, :name, :version, :v2)"),
            {"id": comp_id, "name": component, "version": version, "v2": IMAGES[image_key]},
        )
        await session.execute(
            text(
                "INSERT INTO image_cves_v2 (id, imageidv2, cvebaseinfo_cve, severity, cvss, "
                "cvebaseinfo_epss_epssprobability, origin, componentid, firstimageoccurrence, isfixable, fixedby) "
                "VALUES (:id, :v2, :cve, 3, 7.5, 0.4, :origin, :comp, :seen, :fixable, :fixed_by)"
            ),
            {
                "id": f"row-{i}",
                "v2": IMAGES[image_key],
                "cve": CVE,
                "origin": origin,
                "comp": comp_id,
                "seen": SCAN,
                "fixable": bool(fixed_by),
                "fixed_by": fixed_by,
            },
        )


@pytest.fixture
async def sx_session():
    engine = create_async_engine(PG_URL, poolclass=NullPool, connect_args={"timeout": 3})
    try:
        conn = await engine.connect()
    except Exception as exc:  # noqa: BLE001 - any connection problem means "no test database"
        await engine.dispose()
        pytest.skip(f"PostgreSQL not reachable at {PG_URL}: {exc}")
    schema = f"ia_test_{uuid.uuid4().hex[:12]}"
    trans = await conn.begin()
    try:
        await conn.execute(text(f"CREATE SCHEMA {schema}"))
        await conn.execute(text(f"SET LOCAL search_path TO {schema}"))
        for statement in SCHEMA_SQL.split(";"):
            if "CREATE TABLE" in statement:
                await conn.execute(text(statement))
        session = AsyncSession(bind=conn)
        await _seed(session)
        await effective_scores.refresh_effective_scores(session)
        yield session
    finally:
        await trans.rollback()
        await conn.close()
        await engine.dispose()


TARGET_ID = DEPLOYMENTS["target"][0]
BOTH_CLUSTERS = [("payments", "cluster-a"), ("payments", "cluster-b")]


async def test_findings_cover_only_the_selected_deployment(sx_session):
    rows = await sx.get_deployment_cve_findings(sx_session, CVE, TARGET_ID, BOTH_CLUSTERS)

    assert {r["deployment_id"] for r in rows} == {TARGET_ID}
    assert {(r["image_name"], r["component_name"]) for r in rows} == {
        ("registry.internal/api:1", "libfoo"),
        ("registry.internal/shared:1", "openssl"),
    }
    # zlib lives only in the neighbour deployment of the same namespace.
    assert "zlib" not in {r["component_name"] for r in rows}


async def test_two_feeds_collapse_and_fix_version_is_version_aware(sx_session):
    rows = await sx.get_deployment_cve_findings(sx_session, CVE, TARGET_ID, BOTH_CLUSTERS)
    libfoo = [r for r in rows if r["component_name"] == "libfoo"]
    assert len(libfoo) == 1
    # PEP 440 ordering, never string MAX ("1.9" > "1.10").
    assert libfoo[0]["fixed_by"] == "1.10"


async def test_same_namespace_name_on_other_cluster_is_not_mixed_in(sx_session):
    twin_id = DEPLOYMENTS["twin"][0]
    rows = await sx.get_deployment_cve_findings(sx_session, CVE, twin_id, [("payments", "cluster-b")])
    assert {r["cluster_name"] for r in rows} == {"cluster-b"}
    assert {r["component_name"] for r in rows} == {"openssl"}

    # The target deployment is not reachable through the twin cluster's pair.
    assert await sx.get_deployment_cve_findings(sx_session, CVE, TARGET_ID, [("payments", "cluster-b")]) == []


async def test_invisible_or_unknown_deployment_returns_nothing(sx_session):
    assert await sx.get_deployment_cve_findings(sx_session, CVE, TARGET_ID, []) == []
    assert await sx.get_deployment_cve_findings(sx_session, CVE, TARGET_ID, [("other", "cluster-a")]) == []
    assert await sx.get_deployment_cve_findings(sx_session, "CVE-0000-0000", TARGET_ID, BOTH_CLUSTERS) == []
    unknown = "99999999-9999-9999-9999-999999999999"
    assert await sx.get_deployment_cve_findings(sx_session, CVE, unknown, BOTH_CLUSTERS) == []


async def test_payload_from_real_rows_carries_no_location_names(sx_session):
    rows = await sx.get_deployment_cve_findings(sx_session, CVE, TARGET_ID, BOTH_CLUSTERS)
    context = build_impact_context(CVE, rows, description="A description", is_kev=None)
    serialized = str(context.payload)
    for forbidden in ("payments", "cluster-a", "registry.internal", TARGET_ID):
        assert forbidden not in serialized
    assert [image["image"] for image in context.payload["images"]] == ["image-1", "image-2"]
