"""Dashboard and default /cves list count the same current CVE set.

Both surfaces run the real ``compute_suppression_sets`` and
``compute_remediation_status`` against one shared StackRox/app DB fixture. Only
the StackRox query functions, the chart helpers and the independent workflow
panels are stubbed, so every parity assertion compares the two real code paths.

Fully remediated = every currently affected (cluster, namespace) pair in the
selected scope has a terminal remediation (resolved, legacy verified, wont_fix).
Partial coverage stays current.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI

from app.deps import get_current_user
from app.models.cve_priority import CvePriority, PriorityLevel
from app.models.global_settings import GlobalSettings
from app.models.remediation import Remediation, RemediationStatus
from app.models.risk_acceptance import RiskAcceptance
from app.models.suppression_rule import SuppressionRule, SuppressionStatus, SuppressionType
from app.schemas.dashboard import CveHistoryPoint, RiskAcceptancePipeline
from app.stackrox import queries as sx
from app.stackrox import threat_signals

from .conftest import make_current_user

# (namespace, cluster) pairs, as carried by CurrentUser.namespaces.
A = ("payments", "cluster-a")
B = ("payments", "cluster-b")  # same namespace name, different cluster
C = ("billing", "cluster-a")
D = ("other", "cluster-c")  # outside the team's visibility
ALL_PAIRS = [A, B, C, D]

SETTINGS = SimpleNamespace(min_cvss_score=7.0, min_epss_score=0.1, fix_overdue_threshold_days=30)
OVERDUE_SINCE = datetime.now(UTC) - timedelta(days=60)
RECENT_SINCE = datetime.now(UTC) - timedelta(days=2)

# cve_id: (severity, cvss, epss, fixable, fix overdue, affected pairs)
CVES = {
    "CVE-FULL": (4, 9.8, 0.9, True, True, {A}),
    "CVE-VERIFIED": (4, 9.1, 0.5, True, True, {A}),
    "CVE-WONTFIX": (3, 8.0, 0.4, False, False, {C}),
    "CVE-PARTIAL": (4, 9.0, 0.6, True, True, {A, B}),
    "CVE-INPROG": (4, 8.5, 0.3, True, False, {A}),
    "CVE-OPEN": (3, 7.5, 0.2, False, False, {B}),
    "CVE-REOPENED": (4, 9.3, 0.7, True, True, {A}),
    "CVE-NONE": (4, 9.9, 0.95, True, True, {C}),
    "CVE-PRIO-DONE": (2, 3.0, 0.01, False, False, {A}),
    "CVE-PRIO-OPEN": (2, 3.0, 0.01, False, False, {A}),
    "CVE-LOW": (1, 2.0, 0.001, True, True, {A}),
    "CVE-LOW-DONE": (1, 2.0, 0.001, False, False, {A}),
    "CVE-SUPP": (4, 9.5, 0.8, True, True, {A}),
    "CVE-ELSEWHERE": (4, 9.7, 0.9, True, True, {D}),
    "CVE-WRONG-CLUSTER": (4, 9.2, 0.5, True, False, {B}),
}

# (cve_id, pair, status)
REMEDIATIONS = [
    ("CVE-FULL", A, RemediationStatus.resolved),
    ("CVE-VERIFIED", A, RemediationStatus.verified),
    ("CVE-WONTFIX", C, RemediationStatus.wont_fix),
    ("CVE-PARTIAL", A, RemediationStatus.resolved),
    ("CVE-INPROG", A, RemediationStatus.in_progress),
    ("CVE-OPEN", B, RemediationStatus.open),
    # Reopened after resolve: status is back to in_progress.
    ("CVE-REOPENED", A, RemediationStatus.in_progress),
    ("CVE-PRIO-DONE", A, RemediationStatus.resolved),
    ("CVE-LOW-DONE", A, RemediationStatus.resolved),
    # Not affected at A, so it covers nothing.
    ("CVE-ELSEWHERE", A, RemediationStatus.resolved),
    # Same namespace name on the other cluster never counts.
    ("CVE-WRONG-CLUSTER", A, RemediationStatus.resolved),
]

PRIORITIES = ["CVE-PRIO-DONE", "CVE-PRIO-OPEN"]
SUPPRESSED = ["CVE-SUPP"]
SIGNALS = [
    {"cve_id": "CVE-FULL", "is_kev": True, "known_ransomware_campaign": True},
    {"cve_id": "CVE-VERIFIED", "is_kev": True, "known_ransomware_campaign": None},
    {"cve_id": "CVE-WONTFIX", "is_kev": None, "known_ransomware_campaign": True},
    {"cve_id": "CVE-PARTIAL", "is_kev": True, "known_ransomware_campaign": None},
    {"cve_id": "CVE-OPEN", "is_kev": False, "known_ransomware_campaign": True},
    {"cve_id": "CVE-REOPENED", "is_kev": True, "known_ransomware_campaign": False},
    {"cve_id": "CVE-NONE", "is_kev": True, "known_ransomware_campaign": True},
    {"cve_id": "CVE-LOW", "is_kev": True, "known_ransomware_campaign": None},
    {"cve_id": "CVE-SUPP", "is_kev": True, "known_ransomware_campaign": True},
    {"cve_id": "CVE-ELSEWHERE", "is_kev": True, "known_ransomware_campaign": True},
]

HISTORY = [CveHistoryPoint(date="2026-12-01", critical=5, important=2, moderate=0, low=0, unknown=0)]
PIPELINE = RiskAcceptancePipeline(requested=1, approved=2, rejected=0, expired=0)
CHART_HELPERS = (
    "_sx_severity_distribution",
    "_sx_cves_per_namespace",
    "_sx_cve_trend",
    "_sx_epss_risk_matrix",
    "_sx_cluster_heatmap",
    "_sx_cve_aging",
    "_sx_fixability_breakdown",
)

TEAM = make_current_user(namespaces=[A, B, C])
WILDCARD = make_current_user(namespaces=[], has_all_namespaces=True, user_id="wild-1", username="wild")
SEC_TEAM = make_current_user(is_sec_team=True, has_all_namespaces=True, user_id="sec-1", username="sec")


def _row(cve_id: str) -> dict:
    severity, cvss, epss, fixable, overdue, _pairs = CVES[cve_id]
    return {
        "cve_id": cve_id,
        "severity": severity,
        "cvss": cvss,
        "epss_probability": epss,
        "impact_score": 0.0,
        "fixable": fixable,
        "fixed_by": "1.0" if fixable else None,
        "affected_images": 1,
        "affected_deployments": 1,
        "first_seen": None,
        "fix_available_since": (OVERDUE_SINCE if overdue else RECENT_SINCE) if fixable else None,
    }


def _visible_rows(pairs: set, min_cvss: float, min_epss: float, always_show) -> list[dict]:
    """Scoped StackRox CVE list: floor with always-show bypass, like the SQL."""
    return [
        _row(cve_id)
        for cve_id, (_s, cvss, epss, _f, _o, cve_pairs) in CVES.items()
        if cve_pairs & pairs and ((cvss >= min_cvss and epss >= min_epss) or cve_id in always_show)
    ]


@pytest.fixture
def world(monkeypatch):
    """Mutable remediation state plus StackRox stubs shared by both surfaces."""
    state = {"remediations": list(REMEDIATIONS)}

    async def get_cves_for_namespaces(_db, namespaces, min_cvss, min_epss, always_show):
        return _visible_rows(set(namespaces), min_cvss, min_epss, set(always_show))

    async def get_all_cves(_db, min_cvss, min_epss, always_show):
        return _visible_rows(set(ALL_PAIRS), min_cvss, min_epss, set(always_show))

    async def list_namespaces(_db):
        return [{"namespace": ns, "cluster_name": cl} for ns, cl in ALL_PAIRS]

    async def get_cve_namespace_cluster_map(_db, cve_ids, namespaces):
        allowed = set(ALL_PAIRS if namespaces is None else namespaces)
        mapping = {}
        for cve_id in cve_ids:
            pairs = {(cl, ns) for ns, cl in CVES[cve_id][5] if (ns, cl) in allowed}
            if pairs:
                mapping[cve_id] = pairs
        return mapping

    async def empty_map(*_args, **_kwargs):
        return {}

    monkeypatch.setattr(sx, "get_cves_for_namespaces", get_cves_for_namespaces)
    monkeypatch.setattr(sx, "get_all_cves", get_all_cves)
    monkeypatch.setattr(sx, "list_namespaces", list_namespaces)
    monkeypatch.setattr(sx, "get_cve_namespace_cluster_map", get_cve_namespace_cluster_map)
    monkeypatch.setattr(sx, "get_cve_component_map", empty_map)
    threat_signals.set_threat_signals(SIGNALS)
    return state


def _app_db(state: dict) -> AsyncMock:
    """App DB answering by queried entity; everything else is empty."""

    async def execute(statement):
        result = MagicMock()
        result.scalar.return_value = 0
        result.scalar_one_or_none.return_value = None
        result.scalars.return_value.all.return_value = []
        result.all.return_value = []
        result.__iter__ = lambda self: iter([])
        descriptions = getattr(statement, "column_descriptions", None) or [{}]
        entity = descriptions[0].get("entity")
        if entity is GlobalSettings:
            result.scalar_one_or_none.return_value = SETTINGS
        elif entity is CvePriority:
            result.scalars.return_value.all.return_value = [
                SimpleNamespace(cve_id=cve_id, priority=PriorityLevel.high, deadline=None) for cve_id in PRIORITIES
            ]
        elif entity is Remediation:
            result.scalars.return_value.all.return_value = [
                SimpleNamespace(
                    cve_id=cve_id, namespace=ns, cluster_name=cl, responsibility_key="namespace", status=status
                )
                for cve_id, (ns, cl), status in state["remediations"]
            ]
        elif entity is SuppressionRule:
            result.scalars.return_value.all.return_value = [
                SimpleNamespace(
                    type=SuppressionType.cve,
                    status=SuppressionStatus.approved,
                    cve_id=cve_id,
                    scope={"mode": "all", "targets": []},
                    component_name=None,
                    version_pattern=None,
                )
                for cve_id in SUPPRESSED
            ]
        elif entity is RiskAcceptance:
            result.scalars.return_value.all.return_value = []
        return result

    db = AsyncMock()
    db.execute.side_effect = execute
    return db


@pytest.fixture
def mock_app_db(world) -> AsyncMock:
    # Overrides the conftest fixture so the `app` dependency override uses this DB.
    return _app_db(world)


@pytest.fixture
def dashboard_stubs():
    """Stub only the chart SQL wrappers and the panels that do not read the CVE list."""
    sx_session = MagicMock()
    sx_session.__aenter__ = AsyncMock(return_value=AsyncMock())
    sx_session.__aexit__ = AsyncMock(return_value=False)
    with (
        patch("app.routers.dashboard.StackRoxSessionLocal", return_value=sx_session),
        patch("app.routers.dashboard._cve_history", AsyncMock(return_value=HISTORY)),
        patch("app.routers.dashboard._upcoming_escalations", AsyncMock(return_value=[{"cve_id": "X"}])),
        patch("app.routers.dashboard._ra_pipeline", AsyncMock(return_value=PIPELINE)),
        patch("app.routers.dashboard.mttr_by_severity", AsyncMock(return_value=[])),
        patch("app.routers.dashboard.count_active_workspace", AsyncMock(return_value=2)),
        patch("app.routers.dashboard._sx_severity_distribution", AsyncMock(return_value=[])) as sev,
        patch("app.routers.dashboard._sx_cves_per_namespace", AsyncMock(return_value=[])) as per_ns,
        patch("app.routers.dashboard._sx_cve_trend", AsyncMock(return_value=[])) as trend,
        patch("app.routers.dashboard._sx_epss_risk_matrix", AsyncMock(return_value=[])) as matrix,
        patch("app.routers.dashboard._sx_cluster_heatmap", AsyncMock(return_value=[])) as heatmap,
        patch("app.routers.dashboard._sx_cve_aging", AsyncMock(return_value=[])) as aging,
        patch(
            "app.routers.dashboard._sx_fixability_breakdown",
            AsyncMock(return_value={"fixable": 0, "unfixable": 0}),
        ) as fixability,
    ):
        yield dict(zip(CHART_HELPERS, (sev, per_ns, trend, matrix, heatmap, aging, fixability), strict=True))


def _client(app: FastAPI, user) -> httpx.AsyncClient:
    app.dependency_overrides[get_current_user] = lambda: user
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _dashboard(client: httpx.AsyncClient, params: dict) -> dict:
    resp = await client.get("/api/dashboard", params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _list_ids(client: httpx.AsyncClient, params: dict, **filters) -> set[str]:
    resp = await client.get("/api/cves", params={**params, **filters, "page_size": 200})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    ids = {item["cve_id"] for item in body["items"]}
    assert body["total"] == len(ids)
    return ids


async def _assert_parity(client: httpx.AsyncClient, params: dict) -> tuple[dict, set[str]]:
    data = await _dashboard(client, params)
    current = await _list_ids(client, params)
    assert data["stat_total_cves"] == len(current)
    assert data["stat_fixable_critical_cves"] == len(await _list_ids(client, params, severity=4, fixable="true"))
    assert data["stat_fix_overdue_cves"] == len(await _list_ids(client, params, fix_overdue="true"))
    assert data["stat_kev_cves"] == len(await _list_ids(client, params, kev_only="true"))
    assert data["stat_ransomware_cves"] == len(await _list_ids(client, params, ransomware_only="true"))
    assert data["stat_in_remediation"] == len(await _list_ids(client, params, remediation_status="in_progress"))
    listed = {c["cve_id"] for key in ("priority_cves", "high_epss_cves", "fix_first_cves") for c in data[key]}
    assert listed <= current
    return data, current


TEAM_CURRENT = {
    "CVE-PARTIAL",
    "CVE-INPROG",
    "CVE-OPEN",
    "CVE-REOPENED",
    "CVE-NONE",
    "CVE-PRIO-OPEN",
    "CVE-WRONG-CLUSTER",
}


@pytest.mark.parametrize(
    ("user", "params", "expected_current"),
    [
        pytest.param(TEAM, {}, TEAM_CURRENT, id="team"),
        # Only A in scope: CVE-PARTIAL's single affected pair is resolved there.
        pytest.param(
            TEAM,
            {"cluster": "cluster-a", "namespace": "payments"},
            {"CVE-INPROG", "CVE-REOPENED", "CVE-PRIO-OPEN"},
            id="team-scope-a",
        ),
        # Same namespace name on cluster-b: A's remediations never apply.
        pytest.param(
            TEAM,
            {"cluster": "cluster-b", "namespace": "payments"},
            {"CVE-PARTIAL", "CVE-OPEN", "CVE-WRONG-CLUSTER"},
            id="team-scope-b",
        ),
        # Both payments pairs: B is still affected, so CVE-PARTIAL is current again.
        pytest.param(
            TEAM,
            {"namespace": "payments"},
            {"CVE-PARTIAL", "CVE-INPROG", "CVE-OPEN", "CVE-REOPENED", "CVE-PRIO-OPEN", "CVE-WRONG-CLUSTER"},
            id="team-namespace-both-clusters",
        ),
        # Floor off: CVE-LOW appears, CVE-LOW-DONE stays out as remediated.
        pytest.param(TEAM, {"ignore_thresholds": "true"}, TEAM_CURRENT | {"CVE-LOW"}, id="team-ignore-thresholds"),
        pytest.param(WILDCARD, {}, TEAM_CURRENT | {"CVE-ELSEWHERE"}, id="wildcard"),
        pytest.param(
            WILDCARD,
            {"cluster": "cluster-a", "namespace": "payments"},
            {"CVE-INPROG", "CVE-REOPENED", "CVE-PRIO-OPEN"},
            id="wildcard-scope-a",
        ),
        pytest.param(SEC_TEAM, {}, TEAM_CURRENT | {"CVE-ELSEWHERE", "CVE-LOW"}, id="sec-team"),
        pytest.param(
            SEC_TEAM,
            {"cluster": "cluster-b"},
            {"CVE-PARTIAL", "CVE-OPEN", "CVE-WRONG-CLUSTER"},
            id="sec-team-cluster-b",
        ),
    ],
)
async def test_dashboard_counts_match_default_cve_list(app, dashboard_stubs, user, params, expected_current):
    async with _client(app, user) as client:
        _data, current = await _assert_parity(client, params)
    assert current == expected_current


async def test_team_counters_cover_only_current_cves(app, dashboard_stubs):
    async with _client(app, TEAM) as client:
        data, _current = await _assert_parity(client, {})

    assert data["stat_total_cves"] == 7
    assert data["stat_in_remediation"] == 3  # INPROG, OPEN (open status), REOPENED
    assert data["stat_fixable_critical_cves"] == 5
    assert data["stat_fix_overdue_cves"] == 3
    assert (data["stat_kev_cves"], data["stat_ransomware_cves"]) == (3, 2)
    assert [c["cve_id"] for c in data["priority_cves"]] == ["CVE-PRIO-OPEN"]


async def test_every_chart_gets_suppressed_and_remediated_exclusions(app, dashboard_stubs):
    async with _client(app, TEAM) as client:
        await _dashboard(client, {})

    expected = {"CVE-SUPP", "CVE-FULL", "CVE-VERIFIED", "CVE-WONTFIX", "CVE-PRIO-DONE"}
    for name in CHART_HELPERS:
        args = dashboard_stubs[name].await_args.args
        assert args[4] == expected, name
        # The SQL ANDs the exclusion after the always-show bypass, so a prioritized
        # but fully remediated CVE leaves the charts too.
        assert "CVE-PRIO-DONE" in args[3], name


async def test_ignore_thresholds_excludes_remediated_low_cves_from_charts(app, dashboard_stubs):
    async with _client(app, TEAM) as client:
        await _dashboard(client, {"ignore_thresholds": "true"})

    for name in CHART_HELPERS:
        assert "CVE-LOW-DONE" in dashboard_stubs[name].await_args.args[4], name
        assert "CVE-LOW" not in dashboard_stubs[name].await_args.args[4], name


async def test_reopening_returns_cve_to_both_surfaces(app, dashboard_stubs, world):
    async with _client(app, TEAM) as client:
        before, before_ids = await _assert_parity(client, {})
        world["remediations"] = [
            (cve_id, pair, RemediationStatus.in_progress if cve_id == "CVE-FULL" else status)
            for cve_id, pair, status in world["remediations"]
        ]
        after, after_ids = await _assert_parity(client, {})

    assert "CVE-FULL" not in before_ids
    assert after_ids == before_ids | {"CVE-FULL"}
    assert after["stat_in_remediation"] == before["stat_in_remediation"] + 1
    assert after["stat_kev_cves"] == before["stat_kev_cves"] + 1
    assert after["stat_ransomware_cves"] == before["stat_ransomware_cves"] + 1
    assert "CVE-FULL" not in dashboard_stubs["_sx_severity_distribution"].await_args.args[4]


async def test_all_remediated_zeroes_current_panels_but_keeps_history_and_workflow(app, dashboard_stubs, world):
    terminal = [RemediationStatus.resolved, RemediationStatus.verified, RemediationStatus.wont_fix]
    world["remediations"] = [
        (cve_id, pair, terminal[i % 3])
        for i, (cve_id, pairs) in enumerate((cve_id, spec[5]) for cve_id, spec in CVES.items())
        for pair in sorted(pairs)
    ]

    async with _client(app, TEAM) as client:
        data, current = await _assert_parity(client, {})

    assert current == set()
    for key in (
        "stat_total_cves",
        "stat_fixable_critical_cves",
        "stat_fix_overdue_cves",
        "stat_in_remediation",
        "stat_kev_cves",
        "stat_ransomware_cves",
    ):
        assert data[key] == 0, key
    for key in ("priority_cves", "high_epss_cves", "fix_first_cves"):
        assert data[key] == [], key
    assert data["fix_first_excluded"] == {"risk_accepted": 0, "below_threshold": 0}
    # Stored snapshots and workflow panels are untouched by the current-set filter.
    assert data["cve_history"] == [point.model_dump() for point in HISTORY]
    assert data["stat_escalations"] == 2
    assert data["stat_upcoming_escalations"] == 1
    assert data["risk_acceptance_pipeline"] == PIPELINE.model_dump()
