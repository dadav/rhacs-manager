import time
from unittest.mock import AsyncMock

import pytest

from app.services.image_groups import get_cached_image_groups
from app.stackrox import ui_snapshots
from app.stackrox.queries.images import get_cves_grouped_by_image


@pytest.mark.asyncio
async def test_live_image_groups_use_digest_visibility_and_relational_allowlist():
    session = AsyncMock()
    session.execute.return_value = []
    await get_cves_grouped_by_image(
        session,
        [("team-a", "west")],
        8,
        0.5,
        {"CVE-B"},
        image_name="Image:A",
        allowed_cve_ids=["CVE-A", "CVE-B", "CVE-B"],
    )

    statement, params = session.execute.await_args.args
    sql = str(statement)
    assert "JOIN cve_rows ic ON ic.deployments_id = d.id" in sql
    assert "ic.cvebaseinfo_cve IN (SELECT unnest(CAST(:allowed_cve_ids AS text[])))" in sql
    assert sql.count("(d.namespace, d.clustername) IN (VALUES (:ns_0_ns, :ns_0_cl))") == 2
    assert "GROUP BY ic.cvebaseinfo_cve, ic.image_id" in sql
    assert sql.index("ic.image_name_fullname = :image_name_filter") > sql.index("FROM visible_cves vc")
    assert (params["ns_0_ns"], params["ns_0_cl"]) == ("team-a", "west")
    assert (params["min_cvss"], params["min_epss"], params["always_show"]) == (8, 0.5, ["CVE-B"])


@pytest.mark.asyncio
@pytest.mark.parametrize("namespaces, allowed", [([], None), (None, [])])
async def test_live_image_groups_short_circuit_empty_scope_or_allowlist(namespaces, allowed):
    session = AsyncMock()

    assert await get_cves_grouped_by_image(session, namespaces, allowed_cve_ids=allowed) == []

    session.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_cached_image_groups_preserve_order_and_omit_null_location_labels(monkeypatch):
    finding = dict(is_v2=True, cvss=0, epss=0, critical=None, high=None, medium=None, low=None, fixable=False)
    rows = [
        dict(finding, scan_id="one", cve_id="CVE-SPLIT", cvss=8, high=True),
        dict(finding, scan_id="two", cve_id="CVE-SPLIT", epss=0.5, critical=True, fixable=True),
        dict(finding, scan_id="one", cve_id="CVE-BYPASS"),
        dict(finding, scan_id="three", cve_id="CVE-BYPASS"),
        dict(finding, scan_id="four", cve_id="CVE-SPLIT", cvss=8),
        dict(finding, scan_id="four", cve_id="CVE-EXCLUDED", cvss=10, epss=1),
    ]
    locations = [
        ("two", "sha256:a", None, "d1", None, "west"),
        ("one", "sha256:a", "image:a", "d2", "zeta", "east"),
        ("one", "sha256:a", "image:a", "d2", "zeta", "east"),
        ("two", "sha256:a", "image:a", "d3", "Alpha", None),
        ("three", "sha256:c", "Image:A", "d4", None, None),
        ("three", "sha256:b", "Image:A", "d5", None, None),
        ("four", "sha256:d", "hidden", "d6", "secret", "west"),
    ]
    snapshot = ui_snapshots.Snapshot(
        time.monotonic(),
        tuple(rows),
        tuple(
            dict(
                is_v2=True,
                scan_id=scan,
                image_id=digest,
                image_name_fullname=name,
                deployment_id=deployment,
                namespace=namespace,
                clustername=cluster,
            )
            for scan, digest, name, deployment, namespace, cluster in locations
        ),
    )
    monkeypatch.setattr(ui_snapshots, "get_snapshot", lambda _kind: snapshot)

    groups = await get_cached_image_groups({"CVE-SPLIT", "CVE-BYPASS"}, 8, 0.5, {"CVE-BYPASS", "CVE-EXCLUDED"})

    assert [(row["image_name"], row["image_id"], row["total_cves"]) for row in groups] == [
        ("image:a", "sha256:a", 2),
        ("Image:A", "sha256:b", 1),
        ("Image:A", "sha256:c", 1),
        (None, "sha256:a", 1),
    ]
    assert groups[0] == dict(
        image_name="image:a",
        image_id="sha256:a",
        total_cves=2,
        critical_cves=1,
        high_cves=1,
        medium_cves=0,
        low_cves=0,
        max_cvss=8,
        max_epss=0.5,
        fixable_cves=1,
        affected_deployments=2,
        namespaces=["Alpha", "zeta"],
        clusters=["east"],
    )
    assert groups[1]["namespaces"] == groups[1]["clusters"] == []
    assert groups[3]["namespaces"] == []
    assert groups[3]["clusters"] == ["west"]
