import time
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.routers import dashboard
from app.schemas.cve import CveListItem, SeverityLevel
from app.services import fix_rollup_service, image_groups
from app.services.dashboard_aggregates import summarize_cves, summarize_locations, summarize_trend, trend_cutoff
from app.stackrox import ui_snapshots
from app.stackrox.effective_scores import Score


def test_location_thresholds_are_local_for_namespaces_and_global_for_clusters():
    rows = [
        {"namespace": "payments", "cluster": "east", "cve_id": "CVE-A", "severity": 4, "cvss": 9, "epss": 0.1},
        {"namespace": "payments", "cluster": "west", "cve_id": "CVE-A", "severity": 2, "cvss": 4, "epss": 0.9},
        {"namespace": "payments", "cluster": "east", "cve_id": "CVE-B", "severity": 0, "cvss": 0, "epss": 0},
        {"namespace": "payments", "cluster": "west", "cve_id": "CVE-B", "severity": 1, "cvss": 0, "epss": 0},
        {"namespace": "platform", "cluster": "west", "cve_id": "CVE-C", "severity": 4, "cvss": 10, "epss": 1},
    ]
    for row in rows:
        row["namespaces"] = (row.pop("namespace"),)
        row["clusters"] = (row.pop("cluster"),)
    namespaces, heatmap = summarize_locations(rows, {}, 7, 0.5, {"CVE-B"}, {"CVE-C"})
    assert namespaces == [
        {
            "namespace": "payments",
            "count": 1,
            "cluster_count": 2,
            "unknown": 0,
            "low": 1,
            "moderate": 0,
            "important": 0,
            "critical": 0,
        }
    ]
    assert [(row["cluster"], row["critical"], row["low"], row["total"]) for row in heatmap] == [
        ("east", 1, 1, 2),
        ("west", 1, 1, 2),
    ]


def test_trend_uses_first_occurrence_inside_window_and_in_window_scores():
    since = datetime(2026, 12, 1, 12)
    rows = [
        {"first_seen": since - timedelta(seconds=1), "cve_id": "CVE-A", "severity": 4, "cvss": 9, "epss": 0.9},
        {"first_seen": since, "cve_id": "CVE-A", "severity": 2, "cvss": 4, "epss": 0.1},
        {"first_seen": since + timedelta(days=1), "cve_id": "CVE-A", "severity": 3, "cvss": 7, "epss": 0.8},
        {"first_seen": since, "cve_id": "CVE-B", "severity": 4, "cvss": 10, "epss": 1},
    ]
    assert summarize_trend(rows, {}, since, 7, 0.5, set(), {"CVE-B"}) == [
        {"date": "2026-12-01", "critical": 0, "important": 1, "moderate": 0, "low": 0}
    ]
    assert summarize_trend(rows, {}, since + timedelta(seconds=1), 7, 0.5, set(), {"CVE-B"})[0]["date"] == "2026-12-02"


def test_cve_charts_preserve_null_ages_order_and_zero_buckets():
    now = datetime.now(UTC)
    cves = [
        {
            "cve_id": "CVE-A",
            "severity": 4,
            "cvss": 10,
            "epss_probability": 0.9,
            "fixable": True,
            "age_origin": now - timedelta(days=7, hours=12),
        },
        {"cve_id": "CVE-B", "severity": 0, "cvss": 0, "epss_probability": 0, "fixable": False, "age_origin": None},
        {
            "cve_id": "CVE-C",
            "severity": 0,
            "cvss": 0,
            "epss_probability": 0,
            "fixable": False,
            "age_origin": now - timedelta(days=8, hours=1),
        },
    ]
    severity, matrix, aging, fixability = summarize_cves(cves, empty_scope=False)
    assert severity == [{"severity": 0, "count": 2}, {"severity": 4, "count": 1}]
    assert [row["cve_id"] for row in matrix] == ["CVE-A", "CVE-B", "CVE-C"]
    assert [row["count"] for row in aging] == [0, 1, 0, 0, 0]
    assert fixability == {"fixable": 1, "unfixable": 2}
    assert summarize_cves([], empty_scope=True)[2] == []


@pytest.mark.asyncio
async def test_dashboard_scoped_reads_bypass_snapshots_and_empty_scope_reads_nothing(monkeypatch):
    load_scores = AsyncMock(return_value={})
    load_locations = AsyncMock(return_value=[])
    load_trend = AsyncMock(return_value=[])
    peek = AsyncMock(side_effect=AssertionError("scoped requests must not consult snapshots"))
    monkeypatch.setattr(dashboard, "effective_cve_scores", load_scores)
    monkeypatch.setattr(dashboard, "get_dashboard_locations", load_locations)
    monkeypatch.setattr(dashboard, "_sx_cve_trend", load_trend)
    monkeypatch.setattr(dashboard, "StackRoxSessionLocal", MagicMock())
    monkeypatch.setattr(ui_snapshots, "get_snapshot", peek)
    assert await dashboard._ui_location_and_trend([], 0, 0, set(), set()) == ([], [], [])
    load_scores.assert_not_awaited()
    scope = [("payments", "west")]
    assert await dashboard._ui_location_and_trend(scope, 0, 0, set(), {"CVE-A"}) == ([], [], [])
    assert load_locations.await_args.args[1] == scope
    load_trend.assert_awaited_once_with(scope, 0, 0, set(), {"CVE-A"})
    peek.assert_not_called()


@pytest.mark.asyncio
async def test_dashboard_uses_fresh_locations_and_live_trend_if_coverage_is_insufficient(monkeypatch):
    started = time.monotonic()
    monkeypatch.setattr(
        ui_snapshots,
        "_snapshots",
        {
            ui_snapshots.LOCATIONS: ui_snapshots.Snapshot(started, ()),
            ui_snapshots.TREND: ui_snapshots.Snapshot(started, (), trend_since=trend_cutoff(89)),
        },
    )
    load_trend = AsyncMock(return_value=[{"date": "2026-12-01"}])
    monkeypatch.setattr(dashboard, "effective_cve_scores", AsyncMock(return_value={}))
    monkeypatch.setattr(dashboard, "get_dashboard_locations", AsyncMock(side_effect=AssertionError))
    monkeypatch.setattr(dashboard, "_sx_cve_trend", load_trend)
    assert await dashboard._ui_location_and_trend(None, 0, 0, set(), set()) == ([], [], [{"date": "2026-12-01"}])
    load_trend.assert_awaited_once()


@pytest.mark.asyncio
async def test_image_snapshot_keeps_digest_visibility_and_name_distinct_counts(monkeypatch):
    finding = dict(cve_id="CVE-A", is_v2=True, low=False, medium=False, high=False, critical=True, fixable=True)
    locations = [
        dict(
            is_v2=True,
            scan_id=scan,
            image_id="sha256:a",
            image_name_fullname=name,
            namespace="payments",
            clustername="west",
            deployment_id=deployment,
        )
        for scan, name, deployment in [
            ("scan-one", "image:a", "d1"),
            ("scan-two", "image:a", "d1"),
            ("scan-two", "image:b", "d2"),
            ("no-findings", "image:a", "d3"),
        ]
    ]
    facts = [
        dict(finding, scan_id="scan-one", cvss=9, epss=0.1),
        dict(finding, scan_id="scan-two", cvss=5, epss=0.9, high=True, critical=False, fixable=False),
    ]
    monkeypatch.setattr(
        ui_snapshots,
        "_snapshots",
        {
            ui_snapshots.IMAGES: ui_snapshots.Snapshot(
                time.monotonic(), ui_snapshots._freeze(facts), ui_snapshots._freeze(locations)
            )
        },
    )
    scores = AsyncMock(return_value={})
    monkeypatch.setattr(image_groups, "effective_cve_scores", scores)
    groups = await image_groups.get_cached_image_groups({"CVE-A"}, 8, 0.5, set())
    assert [
        (
            row["image_name"],
            row["total_cves"],
            row["critical_cves"],
            row["high_cves"],
            row["fixable_cves"],
            row["affected_deployments"],
        )
        for row in groups
    ] == [("image:a", 1, 1, 1, 1, 1), ("image:b", 1, 0, 1, 0, 1)]
    scores.return_value = {"CVE-A": Score(severity=1, cvss=3, epss=0.1)}
    assert await image_groups.get_cached_image_groups({"CVE-A"}, 8, 0.5, set()) == []
    assert [row["low_cves"] for row in await image_groups.get_cached_image_groups({"CVE-A"}, 8, 0.5, {"CVE-A"})] == [
        1,
        1,
    ]


@pytest.mark.asyncio
async def test_component_page_enriches_only_ranked_groups_and_counts_unmapped(monkeypatch):
    def cve(cve_id, priority=False):
        return CveListItem(
            cve_id=cve_id,
            severity=SeverityLevel(3),
            cvss=8,
            epss_probability=0.3,
            impact_score=0,
            fixable=True,
            fixed_by=None,
            affected_images=1,
            affected_deployments=1,
            first_seen=None,
            has_priority=priority,
        )

    def row(component, cve_id):
        return dict(
            component_name=component, component_version="1.0", operating_system="rhel", cve_id=cve_id, fixable=True
        )

    summaries = [row("openssl", "CVE-B"), row("kernel", "CVE-A")]
    details = [
        dict(
            summaries[0],
            fixed_by_versions=["1.9", "1.10"],
            image_pairs=[["sha256:a", "image:a"]],
            deployment_ids=["d1"],
            namespaces=["east/payments"],
        )
    ]
    load = AsyncMock(side_effect=[summaries, details])
    monkeypatch.setattr(fix_rollup_service, "get_component_page_facts", load)
    visible = {"CVE-A": cve("CVE-A"), "CVE-B": cve("CVE-B", priority=True), "CVE-C": cve("CVE-C")}
    items, total, unmapped = await fix_rollup_service._component_page(
        object(),
        visible,
        [("payments", "east")],
        image_id=None,
        deployment_name=None,
        deployment_id=None,
        fixable_only=False,
        sort_by="fixable_cves",
        sort_desc=True,
        start=0,
        page_size=1,
        use_snapshot=False,
    )
    assert (total, unmapped) == (2, 1)
    assert [(item.component_name, item.target_version, item.affected_deployments) for item in items] == [
        ("openssl", "1.10", 1)
    ]
    assert load.await_args.kwargs["group_keys"] == [("openssl", "1.0", "rhel")]
