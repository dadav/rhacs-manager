"""Scope-independent CVE scores, executed against a real PostgreSQL.

Each test builds a throwaway copy of the StackRox tables (tests/fixtures/
stackrox_min_schema.sql) inside one transaction that is rolled back afterwards,
seeds a small dual-namespace dataset, loads the effective-score map from it and
runs the real query functions. Skipped when no PostgreSQL is reachable at
STACKROX_TEST_DB_URL (default: the local dev app DB; nothing persists).

Dataset (namespaces team-a/tu and team-b/eu):
  img-stale  team-a, scanned 2026-10-01 (not rescanned since the feed update)
  img-fresh  team-b, scanned 2026-10-27
  img-twin   team-a, scanned 2026-10-27 (same instant as img-fresh)
  legacy     team-a, legacy model only (no v2 scan data)
"""

import os
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.stackrox import effective_scores
from app.stackrox import queries as sx

PG_URL = os.environ.get("STACKROX_TEST_DB_URL", "postgresql+asyncpg://postgres@localhost/rhacs_manager")
SCHEMA_SQL = (Path(__file__).parent / "fixtures" / "stackrox_min_schema.sql").read_text()

TEAM_A = [("team-a", "tu")]
TEAM_B = [("team-b", "eu")]
RED_HAT = 7
DEBIAN = 4

OLD_SCAN = datetime(2026, 10, 1, 8, 0)
NEW_SCAN = datetime(2026, 10, 27, 8, 0)

IMAGES = {
    # key: (images_v2.id, digest, scan time, has v2 scan data)
    "stale": ("v2-stale", "sha256:stale", OLD_SCAN, True),
    "fresh": ("v2-fresh", "sha256:fresh", NEW_SCAN, True),
    "twin": ("v2-twin", "sha256:twin", NEW_SCAN, True),
    "legacy": ("v2-legacy", "sha256:legacy", None, False),
}

DEPLOYMENTS = {
    # key: (namespace, cluster, image keys)
    "dep-a": ("team-a", "tu", ["stale", "twin", "legacy"]),
    "dep-b": ("team-b", "eu", ["fresh"]),
}

# (cve, image key, component, origin, severity, cvss, epss)
V2_ROWS = [
    # Stale 0.0 in team-a, fresh 8.1 in team-b (the reported bug).
    ("CVE-STALE", "stale", "openssl", RED_HAT, 4, 0.0, 0.5),
    ("CVE-STALE", "fresh", "openssl", RED_HAT, 4, 8.1, 0.5),
    # Feed lowered the score: old 8.1, fresh 5.0.
    ("CVE-DOWN", "stale", "curl", RED_HAT, 3, 8.1, 0.5),
    ("CVE-DOWN", "fresh", "curl", RED_HAT, 2, 5.0, 0.5),
    # Two rows tied at the newest scan time for the same component.
    ("CVE-TIE", "fresh", "libx", RED_HAT, 2, 6.7, 0.5),
    ("CVE-TIE", "twin", "libx", RED_HAT, 3, 7.8, 0.5),
    # Per-component key: the newest image only has stdlib (0.0); x/net (5.3) is
    # only on an older image and still current for that component.
    ("CVE-COMP", "stale", "golang.org/x/net", RED_HAT, 2, 5.3, 0.5),
    ("CVE-COMP", "fresh", "stdlib", RED_HAT, 1, 0.0, 0.5),
    # Two feeds.
    ("CVE-FEEDS", "stale", "zlib", RED_HAT, 3, 6.0, 0.5),
    ("CVE-FEEDS", "stale", "zlib", DEBIAN, 2, 7.2, 0.5),
    # Pre-4.11.6 row without a feed: not in the map, raw value stays.
    ("CVE-NULL", "stale", "bash", None, 4, 9.1, 0.5),
    # High CVSS, low EPSS.
    ("CVE-EPSS", "stale", "glibc", RED_HAT, 4, 9.0, 0.05),
    # Only in team-b.
    ("CVE-B-ONLY", "fresh", "openssl", RED_HAT, 4, 9.8, 0.9),
]

# Legacy-model row (image_cves_v2.imageid = digest): never in the map.
LEGACY_ROWS = [("CVE-LEGACY", "legacy", "sudo", RED_HAT, 3, 7.7, 0.5)]


async def _seed(session: AsyncSession) -> None:
    for key, (v2_id, digest, scanned, has_scan) in IMAGES.items():
        await session.execute(
            text(
                "INSERT INTO images_v2 (id, digest, name_fullname, scan_scantime, lastupdated, "
                "scanstats_componentcount) VALUES (:id, :digest, :name, :scanned, :scanned, :count)"
            ),
            {
                "id": v2_id,
                "digest": digest,
                "name": f"registry/{key}:1",
                "scanned": scanned,
                "count": 3 if has_scan else 0,
            },
        )
    for name, (namespace, cluster, image_keys) in DEPLOYMENTS.items():
        dep_id = uuid.uuid4()
        await session.execute(
            text("INSERT INTO deployments (id, name, namespace, clustername) VALUES (:id, :name, :ns, :cl)"),
            {"id": dep_id, "name": name, "ns": namespace, "cl": cluster},
        )
        for idx, key in enumerate(image_keys):
            v2_id, digest, _, _ = IMAGES[key]
            await session.execute(
                text(
                    "INSERT INTO deployments_containers (deployments_id, idx, image_id, image_idv2, "
                    "image_name_fullname) VALUES (:dep, :idx, :digest, :v2, :name)"
                ),
                {"dep": dep_id, "idx": idx, "digest": digest, "v2": v2_id, "name": f"registry/{key}:1"},
            )

    for legacy, rows in ((False, V2_ROWS), (True, LEGACY_ROWS)):
        for i, (cve, image_key, component, origin, severity, cvss, epss) in enumerate(rows):
            v2_id, digest, _, _ = IMAGES[image_key]
            comp_id = f"comp-{cve}-{image_key}-{component}-{origin}-{i}"
            await session.execute(
                text(
                    "INSERT INTO image_component_v2 (id, name, version, imageidv2, imageid) "
                    "VALUES (:id, :name, '1.0', :v2, :digest)"
                ),
                {"id": comp_id, "name": component, "v2": None if legacy else v2_id, "digest": digest},
            )
            await session.execute(
                text(
                    "INSERT INTO image_cves_v2 (id, imageid, imageidv2, cvebaseinfo_cve, severity, cvss, "
                    "cvebaseinfo_epss_epssprobability, origin, componentid, firstimageoccurrence, isfixable) "
                    "VALUES (:id, :imageid, :v2, :cve, :sev, :cvss, :epss, :origin, :comp, :seen, false)"
                ),
                {
                    "id": f"row-{comp_id}",
                    "imageid": digest if legacy else None,
                    "v2": None if legacy else v2_id,
                    "cve": cve,
                    "sev": severity,
                    "cvss": cvss,
                    "epss": epss,
                    "origin": origin,
                    "comp": comp_id,
                    "seen": OLD_SCAN,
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
    schema = f"es_test_{uuid.uuid4().hex[:12]}"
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


def _by_id(rows: list[dict]) -> dict[str, dict]:
    return {r["cve_id"]: r for r in rows}


async def test_scoped_list_and_detail_use_fresh_score_from_other_namespace(sx_session):
    cves = _by_id(await sx.get_cves_for_namespaces(sx_session, TEAM_A, 7.0, 0.1, set()))
    assert float(cves["CVE-STALE"]["cvss"]) == 8.1

    detail = await sx.get_cve_detail(sx_session, "CVE-STALE", TEAM_A)
    assert float(detail["cvss"]) == 8.1


async def test_responsibility_uses_live_inventory_and_visible_occurrences(sx_session):
    from app.models.responsibility_rule import ResponsibilityRule
    from app.services.responsibility_service import build_index, cve_labels

    (workload,) = await sx.search_deployment_inventory(sx_session, "registry/stale")
    assert set(workload["image_names"]) == {"registry/stale:1", "registry/twin:1", "registry/legacy:1"}
    rule = ResponsibilityRule(
        id=uuid.uuid4(),
        cluster_name="tu",
        namespace="team-a",
        deployment_name="dep-a",
        deployment_id=workload["deployment_id"],
        repositories=["registry/stale"],
    )
    index = build_index([rule])
    cves = ["CVE-STALE", "CVE-LEGACY"]
    assert await cve_labels(sx_session, index, cves, TEAM_A) == {"CVE-STALE": "platform", "CVE-LEGACY": "namespace"}
    assert await cve_labels(sx_session, index, cves[:1], TEAM_B) == {"CVE-STALE": "namespace"}
    assert await cve_labels(sx_session, index, cves[:1], TEAM_A + TEAM_B) == {"CVE-STALE": "mixed"}
    rule.deployment_id = str(uuid.uuid4())
    assert await cve_labels(sx_session, build_index([rule]), cves[:1], TEAM_A) == {"CVE-STALE": "namespace"}


async def test_downward_correction_hides_cve_at_threshold(sx_session):
    visible = _by_id(await sx.get_cves_for_namespaces(sx_session, TEAM_A, 7.0, 0.1, set()))
    assert "CVE-DOWN" not in visible

    unfiltered = _by_id(await sx.get_cves_for_namespaces(sx_session, TEAM_A, 0.0, 0.0, set()))
    assert float(unfiltered["CVE-DOWN"]["cvss"]) == 5.0
    assert unfiltered["CVE-DOWN"]["severity"] == 2


async def test_rows_tied_at_newest_scan_take_max(sx_session):
    for scope in (TEAM_A, TEAM_B):
        cves = _by_id(await sx.get_cves_for_namespaces(sx_session, scope, 0.0, 0.0, set()))
        assert float(cves["CVE-TIE"]["cvss"]) == 7.8
        assert cves["CVE-TIE"]["severity"] == 3


async def test_component_is_part_of_freshness_key(sx_session):
    cves = _by_id(await sx.get_cves_for_namespaces(sx_session, TEAM_B, 0.0, 0.0, set()))
    # Freshest image only has stdlib (0.0); x/net's latest rating (5.3) still counts.
    assert float(cves["CVE-COMP"]["cvss"]) == 5.3


async def test_multiple_feeds_cve_max_and_per_feed_ratings(sx_session):
    detail = await sx.get_cve_detail(sx_session, "CVE-FEEDS", TEAM_A)
    assert float(detail["cvss"]) == 7.2
    assert detail["severity"] == 3

    ratings = {r["origin_code"]: r for r in await sx.get_cve_origin_ratings(sx_session, "CVE-FEEDS", TEAM_A)}
    assert (ratings[RED_HAT]["severity"], float(ratings[RED_HAT]["cvss"])) == (3, 6.0)
    assert (ratings[DEBIAN]["severity"], float(ratings[DEBIAN]["cvss"])) == (2, 7.2)


async def test_origin_ratings_use_fresh_feed_score(sx_session):
    ratings = await sx.get_cve_origin_ratings(sx_session, "CVE-STALE", TEAM_A)
    assert [(r["origin_code"], float(r["cvss"])) for r in ratings] == [(RED_HAT, 8.1)]


async def test_null_origin_and_legacy_rows_keep_raw_scores(sx_session):
    cves = _by_id(await sx.get_cves_for_namespaces(sx_session, TEAM_A, 0.0, 0.0, set()))
    assert float(cves["CVE-NULL"]["cvss"]) == 9.1
    assert float(cves["CVE-LEGACY"]["cvss"]) == 7.7


async def test_thresholds_are_conjunctive_and_always_show_bypasses(sx_session):
    visible = _by_id(await sx.get_cves_for_namespaces(sx_session, TEAM_A, 7.0, 0.1, set()))
    assert "CVE-EPSS" not in visible

    bypass = _by_id(await sx.get_cves_for_namespaces(sx_session, TEAM_A, 7.0, 0.1, {"CVE-EPSS", "CVE-DOWN"}))
    assert {"CVE-EPSS", "CVE-DOWN"} <= bypass.keys()


async def test_foreign_namespaces_never_change_membership_or_counts(sx_session):
    cves = _by_id(await sx.get_cves_for_namespaces(sx_session, TEAM_A, 0.0, 0.0, set()))
    assert "CVE-B-ONLY" not in cves
    assert cves.keys() == {
        "CVE-STALE",
        "CVE-DOWN",
        "CVE-TIE",
        "CVE-COMP",
        "CVE-FEEDS",
        "CVE-NULL",
        "CVE-EPSS",
        "CVE-LEGACY",
    }
    assert cves["CVE-STALE"]["affected_images"] == 1
    assert cves["CVE-STALE"]["affected_deployments"] == 1
    components = await sx.get_affected_components(sx_session, "CVE-STALE", TEAM_A)
    assert len(components) == 1


@pytest.mark.parametrize("scope", [TEAM_A, TEAM_B])
async def test_export_batches_match_single_cve_queries(sx_session, scope):
    ids = sorted({row[0] for row in V2_ROWS + LEGACY_ROWS} | {"CVE-ABSENT"})
    for bulk_query, single_query in (
        (sx.get_export_deployments, sx.get_affected_deployments),
        (sx.get_export_components, sx.get_affected_components),
    ):
        batch = await bulk_query(sx_session, ids, scope)
        for cve_id in ids:
            single = await single_query(sx_session, cve_id, scope)
            # The batch query adds deterministic tie breakers to the old order.
            assert sorted(map(repr, batch.get(cve_id, []))) == sorted(map(repr, single))
        assert set(batch) <= set(ids)


async def test_export_batches_keep_cluster_scope_and_deduplicate_feeds(sx_session):
    await sx_session.execute(text("UPDATE deployments SET namespace = 'team-a' WHERE clustername = 'eu'"))
    ids = ["CVE-FEEDS", "CVE-B-ONLY", "CVE-LEGACY"]
    deployments = await sx.get_export_deployments(sx_session, ids, TEAM_A)
    components = await sx.get_export_components(sx_session, ids, TEAM_A)
    assert deployments.keys() == components.keys() == {"CVE-FEEDS", "CVE-LEGACY"}
    assert all(d["cluster_name"] == "tu" for rows in deployments.values() for d in rows)
    assert len(components["CVE-FEEDS"]) == 1
    assert components["CVE-FEEDS"][0]["component_name"] == "zlib"


async def test_export_keeps_deployments_when_component_is_missing(sx_session):
    await sx_session.execute(
        text("UPDATE image_cves_v2 SET componentid = 'missing' WHERE cvebaseinfo_cve = 'CVE-STALE'")
    )
    assert await sx.get_export_components(sx_session, ["CVE-STALE"], TEAM_A) == {}
    deployments = await sx.get_export_deployments(sx_session, ["CVE-STALE"], TEAM_A)
    assert len(deployments["CVE-STALE"]) == 1


async def test_severity_distribution_sums_to_list_count(sx_session):
    cves = await sx.get_cves_for_namespaces(sx_session, TEAM_A, 7.0, 0.1, set())
    buckets = await sx.get_severity_distribution(sx_session, TEAM_A, 7.0, 0.1, set(), set())
    assert sum(b["count"] for b in buckets) == len(cves)
    by_severity = {b["severity"]: b["count"] for b in buckets}
    expected: dict[int, int] = {}
    for c in cves:
        expected[c["severity"]] = expected.get(c["severity"], 0) + 1
    assert by_severity == expected


async def test_escalation_job_query_matches_list_query(sx_session):
    """get_cves_by_namespace_detail (escalation/warning jobs) vs the preview's list query."""
    job = _by_id(await sx.get_cves_by_namespace_detail(sx_session, TEAM_A, 7.0, 0.1, set()))
    preview = _by_id(await sx.get_cves_for_namespaces(sx_session, TEAM_A, 7.0, 0.1, set()))
    assert job.keys() == preview.keys()
    for cve_id in job:
        assert float(job[cve_id]["cvss"]) == float(preview[cve_id]["cvss"])
        assert job[cve_id]["severity"] == preview[cve_id]["severity"]
        # Per-location components feed escalation_candidate_rows (component suppression rules).
        components = job[cve_id]["components"]
        assert components, cve_id
        assert all(len(pair) == 2 and pair[1] == "1.0" for pair in components)


async def test_image_views_use_effective_scores(sx_session):
    image_cves = _by_id(await sx.get_cves_for_image(sx_session, "sha256:stale", TEAM_A, 7.0, 0.1, set()))
    assert float(image_cves["CVE-STALE"]["cvss"]) == 8.1
    assert "CVE-DOWN" not in image_cves

    grouped = {g["image_id"]: g for g in await sx.get_cves_grouped_by_image(sx_session, TEAM_A, 7.0, 0.1, set())}
    list_ids = {c["cve_id"] for c in await sx.get_cves_for_namespaces(sx_session, TEAM_A, 7.0, 0.1, set())}
    stale_ids = {"CVE-STALE", "CVE-FEEDS", "CVE-NULL"}
    assert stale_ids <= list_ids
    assert grouped["sha256:stale"]["total_cves"] == len(stale_ids)


async def test_image_views_respect_allowed_cve_ids(sx_session):
    """Canonical /cves membership constrains image views; per-image aggregation stays in SQL."""
    grouped = {
        g["image_id"]: g
        for g in await sx.get_cves_grouped_by_image(sx_session, TEAM_A, 7.0, 0.1, set(), allowed_cve_ids=["CVE-FEEDS"])
    }
    assert set(grouped) == {"sha256:stale"}
    assert grouped["sha256:stale"]["total_cves"] == 1

    image_cves = await sx.get_cves_for_image(
        sx_session, "sha256:stale", TEAM_A, 7.0, 0.1, set(), allowed_cve_ids=["CVE-FEEDS", "CVE-B-ONLY"]
    )
    assert [c["cve_id"] for c in image_cves] == ["CVE-FEEDS"]

    # An empty canonical set means nothing, never "unrestricted".
    assert await sx.get_cves_grouped_by_image(sx_session, TEAM_A, 0.0, 0.0, set(), allowed_cve_ids=[]) == []
    assert await sx.get_cves_for_image(sx_session, "sha256:stale", None, 0.0, 0.0, set(), allowed_cve_ids=[]) == []


async def test_threshold_preview_matches_list(sx_session):
    preview = await sx.get_threshold_preview(sx_session, 7.0, 0.1)
    all_cves = await sx.get_all_cves(sx_session, 7.0, 0.1, set())
    assert preview["visible_cves"] == len(all_cves)


@pytest.mark.parametrize(
    ("min_cvss", "min_epss", "always_show"),
    [(0.0, 0.0, set()), (7.0, 0.1, set()), (7.0, 0.1, {"CVE-EPSS", "CVE-DOWN"}), (0.0, 0.6, set())],
)
async def test_org_wide_list_threshold_prune_matches_union_of_scopes(sx_session, min_cvss, min_epss, always_show):
    # get_all_cves prunes rows by effective score before grouping; membership must
    # equal the union of the scoped queries, which never prune.
    union = {
        cve_id
        for scope in (TEAM_A, TEAM_B)
        for cve_id in _by_id(await sx.get_cves_for_namespaces(sx_session, scope, min_cvss, min_epss, always_show))
    }
    org = _by_id(await sx.get_all_cves(sx_session, min_cvss, min_epss, always_show))
    assert org.keys() == union
    if (min_cvss, min_epss) == (7.0, 0.1):
        # Stale raw 8.1 must not keep CVE-DOWN (effective 5.0); stale raw 0.0 must not drop CVE-STALE (8.1).
        assert ("CVE-DOWN" in org) == ("CVE-DOWN" in always_show)
        assert "CVE-STALE" in org
        # No map entry: raw scores decide, the prune never drops these.
        assert {"CVE-NULL", "CVE-LEGACY"} <= org.keys()


async def test_without_loaded_map_queries_use_raw_scores(sx_session):
    effective_scores.set_effective_scores([])
    cves = _by_id(await sx.get_cves_for_namespaces(sx_session, TEAM_A, 0.0, 0.0, set()))
    assert float(cves["CVE-STALE"]["cvss"]) == 0.0
    assert float(cves["CVE-DOWN"]["cvss"]) == 8.1


async def test_mttr_severity_uses_effective_severity(sx_session):
    info = await sx.get_cve_severity_and_first_seen(sx_session, ["CVE-DOWN", "CVE-NULL", "CVE-UNKNOWN"])
    # Raw MAX over CVE-DOWN rows is 3 (old scan); the freshest rating is 2.
    assert info["CVE-DOWN"] == (2, OLD_SCAN)
    # No map entry: raw severity.
    assert info["CVE-NULL"] == (4, OLD_SCAN)
    assert "CVE-UNKNOWN" not in info


async def test_epss_matrix_fixable_is_scoped_bool_or(sx_session):
    # The fix exists only on the team-b image; team-a stays unfixable. NULL counts as not fixable.
    await sx_session.execute(
        text("UPDATE image_cves_v2 SET isfixable = true WHERE cvebaseinfo_cve = 'CVE-STALE' AND imageidv2 = 'v2-fresh'")
    )
    await sx_session.execute(text("UPDATE image_cves_v2 SET isfixable = NULL WHERE cvebaseinfo_cve = 'CVE-NULL'"))

    team_b = _by_id(await sx.get_epss_risk_matrix(sx_session, TEAM_B, 0.0, 0.0))
    team_a = _by_id(await sx.get_epss_risk_matrix(sx_session, TEAM_A, 0.0, 0.0))
    org_wide = _by_id(await sx.get_epss_risk_matrix(sx_session, None, 0.0, 0.0))

    assert team_b["CVE-STALE"]["fixable"] is True
    assert team_a["CVE-STALE"]["fixable"] is False
    assert org_wide["CVE-STALE"]["fixable"] is True
    assert team_a["CVE-NULL"]["fixable"] is False


async def test_image_alias_search_keeps_scope_thresholds_and_counts(sx_session):
    matches = ["CVE-STALE", "CVE-EPSS", "CVE-B-ONLY"]
    cves = await sx.get_cves_for_image(
        sx_session, "sha256:stale", TEAM_A, 7.0, 0.1, set(), search="Heartbleed", alias_cve_ids=matches
    )
    assert [cve["cve_id"] for cve in cves] == ["CVE-STALE"]
    grouped = await sx.get_cves_grouped_by_image(
        sx_session, TEAM_A, 7.0, 0.1, set(), search="HEART", alias_cve_ids=matches
    )
    assert len(grouped) == 1
    assert grouped[0]["image_id"] == "sha256:stale"
    assert grouped[0]["total_cves"] == 1
    assert (
        await sx.get_cves_grouped_by_image(sx_session, [], 7.0, 0.1, set(), search="Heartbleed", alias_cve_ids=matches)
        == []
    )


async def test_alias_migration_and_atomic_upsert_on_postgresql(sx_session, monkeypatch):
    import importlib.util
    from unittest.mock import AsyncMock

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    from app.models.audit_log import AuditLog
    from app.models.user import User, UserRole
    from app.services import cve_alias_service
    from tests.conftest import make_current_user

    path = Path(__file__).parents[1] / "alembic/versions/033_cve_aliases.py"
    spec = importlib.util.spec_from_file_location("migration_033_pg", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    connection = await sx_session.connection()
    await connection.run_sync(User.__table__.create)
    await connection.run_sync(AuditLog.__table__.create)

    def migrate(conn, operation):
        with Operations.context(MigrationContext.configure(conn)):
            operation()

    await connection.run_sync(migrate, migration.upgrade)
    user = make_current_user(is_sec_team=True)
    sx_session.add(User(id=user.id, username="security", email="sec@example.com", role=UserRole.sec_team))
    await sx_session.flush()
    monkeypatch.setattr(cve_alias_service.sx, "list_namespaces", AsyncMock(return_value=[]))
    monkeypatch.setattr(cve_alias_service.sx, "get_cve_detail", AsyncMock(return_value={"cve_id": "CVE-STALE"}))
    for names in [["Heartbleed"], ["Heartbleed"], ["Replacement"], []]:
        await cve_alias_service.replace_aliases(sx_session, sx_session, user, "CVE-STALE", names)
        assert await cve_alias_service.load_aliases(sx_session, ["CVE-STALE"]) == {"CVE-STALE": names}
    assert (await sx_session.execute(text("SELECT count(*) FROM audit_log"))).scalar_one() == 3
    await connection.run_sync(migrate, migration.downgrade)
    assert (await sx_session.execute(text("SELECT to_regclass('cve_aliases')"))).scalar_one() is None


async def test_image_alias_search_treats_sql_wildcards_as_literal_text(sx_session):
    for search in ["%", "_", "/"]:
        assert await sx.get_cves_for_image(sx_session, "sha256:stale", TEAM_A, search=search) == []
        assert await sx.get_cves_grouped_by_image(sx_session, TEAM_A, search=search) == []
        items = await sx.get_cves_for_image(
            sx_session, "sha256:stale", TEAM_A, search=search, alias_cve_ids=["CVE-STALE"]
        )
        assert [item["cve_id"] for item in items] == ["CVE-STALE"]
