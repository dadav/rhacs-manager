"""Route-level tests for GET /api/dashboard."""

from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.models.risk_acceptance import RiskAcceptance, RiskStatus
from app.routers.dashboard import bucket_trend_weekly

DASHBOARD_EXPECTED_KEYS = {
    "stat_total_cves",
    "stat_escalations",
    "stat_upcoming_escalations",
    "stat_fixable_critical_cves",
    "stat_open_risk_acceptances",
    "stat_in_remediation",
    "stat_kev_cves",
    "stat_ransomware_cves",
    "severity_distribution",
    "cves_per_namespace",
    "priority_cves",
    "high_epss_cves",
    "cve_trend",
    "epss_matrix",
    "cluster_heatmap",
    "aging_distribution",
    "risk_acceptance_pipeline",
    "fixability_breakdown",
    "cve_history",
    "mttr_by_severity",
    "fix_first_cves",
    "fix_first_excluded",
}


def _patch_sx_queries():
    """Return a patch context that mocks all StackRox query functions used by the dashboard."""
    mock_sx = AsyncMock()
    mock_sx.get_all_cves.return_value = [
        {
            "cve_id": "CVE-2024-0001",
            "severity": 4,
            "cvss": 9.8,
            "epss_probability": 0.95,
            "impact_score": 9.0,
            "fixable": True,
            "fixed_by": "1.2.3",
            "affected_images": 2,
            "affected_deployments": 3,
            "first_seen": None,
            "published_on": None,
        },
    ]
    mock_sx.get_cves_for_namespaces.return_value = mock_sx.get_all_cves.return_value
    mock_sx.get_severity_distribution.return_value = [{"severity": 4, "count": 1}]
    mock_sx.get_cves_per_namespace.return_value = []
    mock_sx.get_cve_trend.return_value = []
    mock_sx.get_epss_risk_matrix.return_value = []
    mock_sx.get_cluster_heatmap.return_value = []
    mock_sx.get_cve_aging.return_value = []
    mock_sx.get_fixability_breakdown.return_value = {"fixable": 1, "unfixable": 0}
    mock_sx.get_snapshot_counts.return_value = []
    mock_sx.list_namespaces.return_value = []
    return mock_sx


@pytest.fixture
def sx_mock():
    mock_sx = _patch_sx_queries()
    with (
        patch("app.routers.dashboard.sx", mock_sx),
        patch("app.routers.dashboard.StackRoxSessionLocal") as mock_session_local,
        patch("app.routers.dashboard.AppSessionLocal") as mock_app_session_local,
    ):
        # Make StackRoxSessionLocal() context manager return a mock session that proxies to sx_mock
        sx_session = AsyncMock()
        mock_session_local.return_value.__aenter__ = AsyncMock(return_value=sx_session)
        mock_session_local.return_value.__aexit__ = AsyncMock(return_value=False)

        # Make AppSessionLocal() context manager return a mock session
        app_session = AsyncMock()
        app_result = AsyncMock()
        app_result.scalar.return_value = 0
        app_result.scalars.return_value.all.return_value = []
        app_session.execute.return_value = app_result
        mock_app_session_local.return_value.__aenter__ = AsyncMock(return_value=app_session)
        mock_app_session_local.return_value.__aexit__ = AsyncMock(return_value=False)

        # Patch the helper functions that open their own sessions
        with (
            patch("app.routers.dashboard._sx_severity_distribution", return_value=[{"severity": 4, "count": 1}]),
            patch("app.routers.dashboard._sx_cves_per_namespace", return_value=[]),
            patch("app.routers.dashboard._sx_cve_trend", return_value=[]),
            patch("app.routers.dashboard._sx_epss_risk_matrix", return_value=[]),
            patch("app.routers.dashboard._sx_cluster_heatmap", return_value=[]),
            patch("app.routers.dashboard._sx_cve_aging", return_value=[]),
            patch("app.routers.dashboard._sx_fixability_breakdown", return_value={"fixable": 1, "unfixable": 0}),
            patch("app.routers.dashboard._cve_history", return_value=[]),
            patch("app.routers.dashboard._upcoming_escalations", return_value=[]),
            patch("app.routers.dashboard._ra_pipeline") as mock_ra_pipeline,
            patch("app.routers.dashboard.mttr_by_severity", return_value=[]),
            patch("app.routers.dashboard.compute_remediation_status", AsyncMock(return_value={})),
        ):
            from app.schemas.dashboard import RiskAcceptancePipeline

            mock_ra_pipeline.return_value = RiskAcceptancePipeline(requested=0, approved=0, rejected=0, expired=0)
            yield mock_sx


async def test_dashboard_returns_200_sec_team(sec_team_client: httpx.AsyncClient, sx_mock):
    resp = await sec_team_client.get("/api/dashboard")
    assert resp.status_code == 200


async def test_dashboard_response_has_all_keys(sec_team_client: httpx.AsyncClient, sx_mock):
    resp = await sec_team_client.get("/api/dashboard")
    data = resp.json()
    assert DASHBOARD_EXPECTED_KEYS.issubset(data.keys()), f"Missing keys: {DASHBOARD_EXPECTED_KEYS - data.keys()}"


async def test_dashboard_stat_total_cves(sec_team_client: httpx.AsyncClient, sx_mock):
    resp = await sec_team_client.get("/api/dashboard")
    data = resp.json()
    # sx mock returns 1 CVE
    assert data["stat_total_cves"] == 1


async def test_dashboard_severity_distribution_shape(sec_team_client: httpx.AsyncClient, sx_mock):
    resp = await sec_team_client.get("/api/dashboard")
    data = resp.json()
    assert isinstance(data["severity_distribution"], list)
    if data["severity_distribution"]:
        entry = data["severity_distribution"][0]
        assert "severity" in entry
        assert "count" in entry


async def test_dashboard_epss_matrix_includes_fixable(sec_team_client: httpx.AsyncClient, sx_mock):
    from app.stackrox.threat_signals import set_threat_signals

    set_threat_signals(
        [
            {"cve_id": "CVE-2024-0001", "is_kev": True, "known_ransomware_campaign": False},
        ]
    )
    matrix_rows = [
        {"cve_id": "CVE-2024-0001", "cvss": 9.8, "epss": 0.95, "severity": 4, "fixable": True},
        {"cve_id": "CVE-2024-0002", "cvss": 5.0, "epss": 0.02, "severity": 2, "fixable": False},
    ]
    with patch("app.routers.dashboard._sx_epss_risk_matrix", return_value=matrix_rows):
        resp = await sec_team_client.get("/api/dashboard")
    assert resp.status_code == 200
    fixable_by_cve = {p["cve_id"]: p["fixable"] for p in resp.json()["epss_matrix"]}
    assert fixable_by_cve == {"CVE-2024-0001": True, "CVE-2024-0002": False}
    flags = {p["cve_id"]: (p["is_kev"], p["known_ransomware_campaign"]) for p in resp.json()["epss_matrix"]}
    assert flags == {"CVE-2024-0001": (True, False), "CVE-2024-0002": (None, None)}


async def test_dashboard_team_member_no_namespaces_returns_zeros(app, sx_mock):
    """A team member with no namespaces should get an empty dashboard, not a 403."""
    from app.deps import get_current_user
    from tests.conftest import make_current_user

    empty_user = make_current_user(namespaces=[], has_all_namespaces=False)
    app.dependency_overrides[get_current_user] = lambda: empty_user
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    resp = await client.get("/api/dashboard")
    assert resp.status_code == 200
    data = resp.json()
    assert data["stat_total_cves"] == 0


async def test_dashboard_excludes_suppressed_cves(sec_team_client: httpx.AsyncClient, sx_mock):
    """CVEs hidden by approved suppression rules must not inflate the stat panels.

    The /cves list hides suppressed CVEs by default (show_suppressed=False), so the
    dashboard panels must drop the same CVEs to keep both counts in agreement.
    """
    # The single mocked CVE (CVE-2024-0001, critical + fixable) is fully suppressed.
    with patch(
        "app.routers.dashboard.compute_suppression_sets",
        AsyncMock(return_value=({"CVE-2024-0001"}, set())),
    ):
        resp = await sec_team_client.get("/api/dashboard")

    assert resp.status_code == 200
    data = resp.json()
    assert data["stat_total_cves"] == 0
    assert data["stat_fixable_critical_cves"] == 0


async def test_dashboard_remediation_stats_default_zero(sec_team_client: httpx.AsyncClient, sx_mock):
    """With no remediations, progress stats are zero and the total is unchanged."""
    resp = await sec_team_client.get("/api/dashboard")
    data = resp.json()
    assert data["stat_in_remediation"] == 0
    assert data["stat_total_cves"] == 1


async def test_dashboard_remediation_stats_counts(sec_team_client: httpx.AsyncClient, sx_mock):
    """An in-progress CVE stays current and counts as in remediation."""
    with patch(
        "app.routers.dashboard.compute_remediation_status",
        AsyncMock(return_value={"CVE-2024-0001": "in_progress"}),
    ):
        resp = await sec_team_client.get("/api/dashboard")
    data = resp.json()
    assert data["stat_in_remediation"] == 1
    assert data["stat_total_cves"] == 1


async def test_dashboard_excludes_fully_remediated_cves(sec_team_client: httpx.AsyncClient, sx_mock):
    """Fully remediated CVEs leave the current set, like in the default /cves list."""
    with patch(
        "app.routers.dashboard.compute_remediation_status",
        AsyncMock(return_value={"CVE-2024-0001": "remediated"}),
    ):
        data = (await sec_team_client.get("/api/dashboard")).json()
    assert data["stat_total_cves"] == 0
    assert data["stat_fixable_critical_cves"] == 0
    assert data["stat_in_remediation"] == 0
    assert data["fix_first_cves"] == []
    assert data["high_epss_cves"] == []


async def test_dashboard_fixability_breakdown(sec_team_client: httpx.AsyncClient, sx_mock):
    resp = await sec_team_client.get("/api/dashboard")
    data = resp.json()
    fb = data["fixability_breakdown"]
    assert "fixable" in fb
    assert "unfixable" in fb


async def test_dashboard_fix_first_includes_actionable_cve(sec_team_client: httpx.AsyncClient, sx_mock):
    """The fix-first list surfaces the actionable (fixable, not risk-accepted) CVE."""
    resp = await sec_team_client.get("/api/dashboard")
    data = resp.json()
    assert isinstance(data["fix_first_cves"], list)
    assert [c["cve_id"] for c in data["fix_first_cves"]] == ["CVE-2024-0001"]


@pytest.mark.parametrize("client_name", ["team_member_client", "sec_team_client"])
@pytest.mark.parametrize("status", [RiskStatus.requested, RiskStatus.approved])
@pytest.mark.parametrize(
    "scope, expected_accepted",
    [
        ({"mode": "namespace", "targets": [{"namespace": "frontend", "cluster_name": "cluster-b"}]}, False),
        ({"mode": "namespace", "targets": [{"namespace": "foreign", "cluster_name": "cluster-a"}]}, False),
        ({"mode": "namespace", "targets": [{"namespace": "payments", "cluster_name": "cluster-b"}]}, False),
        ({"mode": "namespace", "targets": [{"namespace": "payments", "cluster_name": "cluster-a"}]}, True),
        ({"mode": "all", "targets": []}, True),
        ({}, True),
    ],
    ids=["other-visible-namespace", "foreign-namespace", "other-cluster", "matching", "global", "legacy-global"],
)
async def test_dashboard_risk_acceptance_respects_selected_scope(
    request, client_name, status, scope, expected_accepted, mock_app_db, sx_mock
):
    acceptance = RiskAcceptance(
        cve_id="CVE-2024-0001",
        status=status,
        scope=scope,
        created_by="test-user-1",
    )
    empty_result = mock_app_db.execute.return_value
    ra_result = MagicMock()
    ra_result.scalars.return_value.all.return_value = [acceptance]
    ra_result.scalar.return_value = 0
    mock_app_db.execute.side_effect = lambda stmt: (
        ra_result if stmt.column_descriptions[0].get("entity") is RiskAcceptance else empty_result
    )

    sx_mock.list_namespaces.return_value = [{"namespace": "payments", "cluster_name": "cluster-a"}]
    client = request.getfixturevalue(client_name)
    response = await client.get("/api/dashboard?cluster=cluster-a&namespace=payments")

    assert response.status_code == 200
    data = response.json()
    assert data["stat_total_cves"] == 1
    assert [c["cve_id"] for c in data["fix_first_cves"]] == ([] if expected_accepted else ["CVE-2024-0001"])
    assert data["fix_first_excluded"] == {"risk_accepted": int(expected_accepted), "below_threshold": 0}
    assert data["high_epss_cves"][0]["has_risk_acceptance"] is expected_accepted
    always_show = sx_mock.get_cves_for_namespaces.call_args.args[4]
    assert ("CVE-2024-0001" in always_show) is expected_accepted


async def test_dashboard_fix_first_has_plain_cve_rows(team_member_client: httpx.AsyncClient, sx_mock):
    resp = await team_member_client.get("/api/dashboard")
    row = resp.json()["fix_first_cves"][0]
    assert row["fixable"] is True
    assert "component_fixes" not in row
    sx_mock.get_cve_component_fixes.assert_not_awaited()


async def test_dashboard_ignore_thresholds_drops_floor_for_team_member(team_member_client: httpx.AsyncClient, sx_mock):
    """ignore_thresholds=true removes the global floor and uses unfiltered snapshot counts."""
    with (
        patch("app.routers.dashboard._sx_severity_distribution", return_value=[]) as severity,
        patch("app.routers.dashboard._cve_history", return_value=[]) as history,
    ):
        resp = await team_member_client.get("/api/dashboard?ignore_thresholds=true")

    assert resp.status_code == 200
    _, _, min_cvss, min_epss, _ = sx_mock.get_cves_for_namespaces.await_args.args
    assert (min_cvss, min_epss) == (0.0, 0.0)
    _, sev_min_cvss, sev_min_epss, _, _ = severity.call_args.args
    assert (sev_min_cvss, sev_min_epss) == (0.0, 0.0)
    assert history.call_args.kwargs["use_visible_counts"] is False


def _cve_row(cve_id: str, *, severity: int, cvss: float, epss: float) -> dict:
    return {
        "cve_id": cve_id,
        "severity": severity,
        "cvss": cvss,
        "epss_probability": epss,
        "impact_score": 0.0,
        "fixable": True,
        "fixed_by": "1.0",
        "affected_images": 1,
        "affected_deployments": 1,
        "first_seen": None,
        "published_on": None,
    }


async def test_dashboard_fix_first_keeps_global_floor_with_ignore_thresholds(
    team_member_client: httpx.AsyncClient, sx_mock, kev_signals
):
    """Noise CVEs below the global floor never enter fix-first, even with ignore_thresholds."""
    sx_mock.get_cves_for_namespaces.return_value = [
        _cve_row("CVE-LOW-NOISE", severity=1, cvss=3.0, epss=0.9),
        _cve_row("CVE-CRIT", severity=4, cvss=9.8, epss=0.02),
        _cve_row("CVE-HIGH", severity=3, cvss=8.0, epss=0.5),
        _cve_row("CVE-KEV-ONLY", severity=1, cvss=2.0, epss=0.0),
    ]
    settings = SimpleNamespace(min_cvss_score=7.0, min_epss_score=0.01, fix_overdue_threshold_days=30)
    with patch("app.routers.dashboard._get_settings", AsyncMock(return_value=settings)):
        resp = await team_member_client.get("/api/dashboard?ignore_thresholds=true")

    assert resp.status_code == 200
    data = resp.json()
    assert data["stat_total_cves"] == 4
    # KEV never bypasses the floor; severity ranks before EPSS.
    assert [c["cve_id"] for c in data["fix_first_cves"]] == ["CVE-CRIT", "CVE-HIGH"]
    assert data["fix_first_excluded"] == {"risk_accepted": 0, "below_threshold": 2}


async def test_dashboard_fix_first_reports_single_cve_below_floor(team_member_client: httpx.AsyncClient, sx_mock):
    """A namespace whose only visible CVE is below the global floor gets an explained empty list."""
    sx_mock.get_cves_for_namespaces.return_value = [_cve_row("CVE-ONLY", severity=2, cvss=5.0, epss=0.001)]
    settings = SimpleNamespace(min_cvss_score=7.0, min_epss_score=0.01, fix_overdue_threshold_days=30)
    with patch("app.routers.dashboard._get_settings", AsyncMock(return_value=settings)):
        resp = await team_member_client.get("/api/dashboard?ignore_thresholds=true")

    assert resp.status_code == 200
    data = resp.json()
    assert data["stat_total_cves"] == 1
    assert data["fix_first_cves"] == []
    assert data["fix_first_excluded"] == {"risk_accepted": 0, "below_threshold": 1}


async def test_dashboard_default_keeps_visible_counts_for_team_member(team_member_client: httpx.AsyncClient, sx_mock):
    with patch("app.routers.dashboard._cve_history", return_value=[]) as history:
        resp = await team_member_client.get("/api/dashboard")

    assert resp.status_code == 200
    assert history.call_args.kwargs["use_visible_counts"] is True


def test_weekly_trend_zero_fills_and_preserves_sums_across_year_boundary():
    rows = [
        {"date": "2025-12-28", "critical": 2, "important": 1},
        {"date": "2025-12-29", "critical": 3, "moderate": 4},
        {"date": "2026-01-04", "low": 5},
        {"date": "2026-01-05", "important": 6},
    ]
    buckets = bucket_trend_weekly(rows, date(2026, 1, 12), days=22)
    assert [b["date"] for b in buckets] == ["2025-12-15", "2025-12-22", "2025-12-29", "2026-01-05", "2026-01-12"]
    assert buckets[2] == {"date": "2025-12-29", "critical": 3, "important": 0, "moderate": 4, "low": 5}
    for key in ("critical", "important", "moderate", "low"):
        assert sum(b[key] for b in buckets) == sum(r.get(key, 0) for r in rows)
        assert buckets[0][key] == buckets[-1][key] == 0
    assert all(date.fromisoformat(b["date"]).weekday() == 0 for b in buckets)


def test_weekly_trend_empty_input_keeps_entire_window():
    buckets = bucket_trend_weekly([], date(2026, 11, 11))
    assert buckets[0]["date"] == "2026-08-10"
    assert buckets[-1]["date"] == "2026-11-09"
    assert len(buckets) == 14
    assert all(b[key] == 0 for b in buckets for key in ("critical", "important", "moderate", "low"))


async def test_dashboard_trend_returns_weekly_zero_filled_buckets(team_member_client, sx_mock):
    resp = await team_member_client.get("/api/dashboard")
    trend = resp.json()["cve_trend"]
    assert len(trend) in (13, 14)
    assert all(date.fromisoformat(b["date"]).weekday() == 0 for b in trend)


# --- threat signals (CISA KEV / ransomware) ---


@pytest.fixture
def kev_signals():
    from app.stackrox import threat_signals

    return threat_signals.set_threat_signals(
        [
            {"cve_id": "CVE-2024-0001", "is_kev": True, "known_ransomware_campaign": True},
            {"cve_id": "CVE-KEV-ONLY", "is_kev": True, "known_ransomware_campaign": None},
        ]
    )


async def test_dashboard_kev_never_bypasses_list_or_chart_floor(team_member_client, sx_mock, kev_signals):
    with (
        patch("app.routers.dashboard._sx_severity_distribution", return_value=[]) as severity,
        patch("app.routers.dashboard._sx_cves_per_namespace", return_value=[]) as per_namespace,
        patch("app.routers.dashboard._sx_cve_trend", return_value=[]) as trend,
        patch("app.routers.dashboard._sx_epss_risk_matrix", return_value=[]) as matrix,
        patch("app.routers.dashboard._sx_cluster_heatmap", return_value=[]) as heatmap,
        patch("app.routers.dashboard._sx_cve_aging", return_value=[]) as aging,
        patch("app.routers.dashboard._sx_fixability_breakdown", return_value={"fixable": 0, "unfixable": 0}) as fix,
    ):
        resp = await team_member_client.get("/api/dashboard")

    assert resp.status_code == 200
    list_bypass = sx_mock.get_cves_for_namespaces.await_args.args[4]
    assert kev_signals.kev_cve_ids.isdisjoint(list_bypass)
    for chart in (severity, per_namespace, trend, matrix, heatmap, aging, fix):
        assert chart.call_args.args[3] == list_bypass


async def test_dashboard_stat_cards_and_labels(team_member_client, sx_mock, kev_signals):
    resp = await team_member_client.get("/api/dashboard")

    data = resp.json()
    assert (data["stat_kev_cves"], data["stat_ransomware_cves"]) == (1, 1)
    row = data["fix_first_cves"][0]
    assert (row["is_kev"], row["known_ransomware_campaign"]) == (True, True)


async def test_dashboard_stat_cards_skip_remediated_cves(team_member_client, sx_mock, kev_signals):
    with patch(
        "app.routers.dashboard.compute_remediation_status",
        AsyncMock(return_value={"CVE-2024-0001": "remediated"}),
    ):
        data = (await team_member_client.get("/api/dashboard")).json()

    assert (data["stat_kev_cves"], data["stat_ransomware_cves"]) == (0, 0)
    assert data["stat_total_cves"] == 0


async def test_dashboard_answers_503_without_threat_signals(team_member_client, sx_mock):
    import time

    from app.stackrox import threat_signals

    threat_signals.reset_threat_signals()
    threat_signals._last_failed_at = time.monotonic()

    resp = await team_member_client.get("/api/dashboard", headers={"Accept-Language": "en"})

    assert resp.status_code == 503
    assert "KEV" in resp.json()["detail"]


async def test_dashboard_cancels_independent_panels_when_cve_phase_fails(team_member_client, sx_mock):
    import asyncio

    from app.i18n import ApiError

    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def slow_upcoming(*_args, **_kwargs):
        started.set()
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return []

    async def failing_signals():
        await started.wait()
        raise ApiError(503, "threat_signals_unavailable")

    with (
        patch("app.routers.dashboard._upcoming_escalations", slow_upcoming),
        patch("app.routers.dashboard.require_threat_signals", failing_signals),
    ):
        resp = await asyncio.wait_for(team_member_client.get("/api/dashboard"), timeout=5)

    assert resp.status_code == 503
    assert cancelled.is_set()
