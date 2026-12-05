"""Risk acceptances only count inside the authorized, narrowed view scope.

An active (requested/approved) risk acceptance bypasses the CVSS/EPSS floor and
labels a CVE, but only where its scope overlaps the resolved view pairs (or is
global). Foreign acceptances must never change membership or labels in
``fetch_filtered_cves`` or in the surfaces built on it (list, export, image
membership, team digest) and must agree with the dashboard.

These tests run the real ``fetch_filtered_cves``; only StackRox and the app DB
are stubbed. The stubbed StackRox applies the floor with the ``always_show``
bypass like the SQL does.
"""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest

import app.services.cve_filter_service as svc
from app.deps import get_current_user
from app.models.global_settings import GlobalSettings
from app.models.risk_acceptance import RiskAcceptance, RiskStatus
from app.stackrox import threat_signals

from .conftest import make_current_user
from .test_router_dashboard import sx_mock  # noqa: F401  # requested via request.getfixturevalue

PAYMENTS = ("payments", "cluster-a")
FOREIGN = ("foreign", "cluster-a")
PAYMENTS_B = ("payments", "cluster-b")
FRONTEND = ("frontend", "cluster-b")
ALL_PAIRS = [PAYMENTS, FOREIGN, PAYMENTS_B, FRONTEND]
SETTINGS = SimpleNamespace(min_cvss_score=7.0, min_epss_score=0.1, fix_overdue_threshold_days=30)

# StackRox rows: (cve_id, cvss, epss, affected namespace pairs)
ROWS = [
    ("CVE-KEV-LOW", 3.0, 0.01, {PAYMENTS, FOREIGN, PAYMENTS_B, FRONTEND}),  # below the floor, CISA KEV
    ("CVE-RANSOM", 9.0, 0.5, {PAYMENTS}),  # above the floor, KEV + ransomware
    ("CVE-LOW", 2.0, 0.0, {PAYMENTS}),  # below the floor, not flagged
]
SIGNALS = [
    {"cve_id": "CVE-KEV-LOW", "is_kev": True, "known_ransomware_campaign": None},
    {"cve_id": "CVE-RANSOM", "is_kev": True, "known_ransomware_campaign": True},
]

TEAM = make_current_user(namespaces=[PAYMENTS])
WILDCARD = make_current_user(namespaces=[], has_all_namespaces=True, user_id="wildcard-user")
SEC_TEAM = make_current_user(is_sec_team=True, has_all_namespaces=True, user_id="sec-user")


def _ns_scope(*pairs: tuple[str, str]) -> dict:
    return {"mode": "namespace", "targets": [{"namespace": ns, "cluster_name": cl} for ns, cl in pairs]}


def _ra(
    cve_id: str, scope: dict, *, status: RiskStatus = RiskStatus.approved, created_by: str = "other-user"
) -> RiskAcceptance:
    return RiskAcceptance(id=uuid4(), cve_id=cve_id, status=status, scope=scope, created_by=created_by)


def _row(cve_id: str, cvss: float, epss: float) -> dict:
    return {
        "cve_id": cve_id,
        "severity": 3,
        "cvss": cvss,
        "epss_probability": epss,
        "impact_score": 0.0,
        "fixable": False,
        "fixed_by": None,
        "affected_images": 1,
        "affected_deployments": 1,
        "first_seen": None,
    }


def _app_db(acceptances=()) -> AsyncMock:
    """App DB answering by queried entity: settings and the given RAs, everything else empty.

    RA statements return every given RA; the SQL status filter is not exercised here,
    so callers only pass requested/approved RAs.
    """
    acceptances = list(acceptances)

    async def execute(statement):
        result = MagicMock()
        result.scalar.return_value = 0
        result.scalar_one_or_none.return_value = None
        result.scalars.return_value.all.return_value = []
        result.all.return_value = []
        rows: list[tuple] = []
        descriptions = getattr(statement, "column_descriptions", None) or [{}]
        entity = descriptions[0].get("entity")
        if entity is GlobalSettings:
            result.scalar_one_or_none.return_value = SETTINGS
        elif entity is RiskAcceptance:
            result.scalars.return_value.all.return_value = acceptances
            rows = [(ra.cve_id,) for ra in acceptances]
        result.__iter__ = lambda _self: iter(rows)
        return result

    db = AsyncMock()
    db.execute.side_effect = execute
    return db


@pytest.fixture
def sx_stub(monkeypatch):
    """Floor-enforcing StackRox stub patched into the shared queries module."""
    calls: dict = {}

    def visible(pairs, min_cvss, min_epss, always_show):
        return [
            _row(cve_id, cvss, epss)
            for cve_id, cvss, epss, cve_pairs in ROWS
            if cve_pairs & set(pairs) and ((cvss >= min_cvss and epss >= min_epss) or cve_id in always_show)
        ]

    async def get_cves_for_namespaces(_sx, namespaces, min_cvss, min_epss, always_show):
        calls.update(source="namespaces", namespaces=list(namespaces), always_show=set(always_show))
        return visible(namespaces, min_cvss, min_epss, always_show)

    async def get_all_cves(_sx, min_cvss, min_epss, always_show):
        calls.update(source="all", namespaces=None, always_show=set(always_show))
        return visible(ALL_PAIRS, min_cvss, min_epss, always_show)

    async def list_namespaces(_sx):
        return [{"namespace": ns, "cluster_name": cl} for ns, cl in ALL_PAIRS]

    async def get_cves_grouped_by_image(
        _sx, namespaces, min_cvss, min_epss, always_show, *, allowed_cve_ids, **_filters
    ):
        pairs = ALL_PAIRS if namespaces is None else namespaces
        members = {r["cve_id"] for r in visible(pairs, min_cvss, min_epss, always_show)} & set(allowed_cve_ids)
        calls["image_members"] = members
        if not members:
            return []
        return [
            {
                "image_name": "registry/app:1",
                "image_id": "img-1",
                "total_cves": len(members),
                "critical_cves": 0,
                "high_cves": 0,
                "medium_cves": len(members),
                "low_cves": 0,
                "max_cvss": 9.0,
                "max_epss": 0.5,
                "fixable_cves": 0,
                "affected_deployments": 1,
                "namespaces": ["payments"],
                "clusters": ["cluster-a"],
            }
        ]

    async def empty_map(*_args, **_kwargs):
        return {}

    async def no_rows(*_args, **_kwargs):
        return []

    monkeypatch.setattr(svc.sx, "get_cves_for_namespaces", get_cves_for_namespaces)
    monkeypatch.setattr(svc.sx, "get_all_cves", get_all_cves)
    monkeypatch.setattr(svc.sx, "list_namespaces", list_namespaces)
    monkeypatch.setattr(svc.sx, "get_cves_grouped_by_image", get_cves_grouped_by_image)
    monkeypatch.setattr(svc.sx, "get_cve_component_map", empty_map)
    monkeypatch.setattr(svc.sx, "get_cve_namespace_cluster_map", empty_map)
    monkeypatch.setattr(svc.sx, "get_export_deployments", empty_map)
    monkeypatch.setattr(svc.sx, "get_export_components", empty_map)
    monkeypatch.setattr(svc.sx, "get_component_cve_rows", no_rows)
    return SimpleNamespace(
        calls=calls,
        get_cves_for_namespaces=get_cves_for_namespaces,
        get_all_cves=get_all_cves,
        list_namespaces=list_namespaces,
    )


async def _fetch(user, acceptances, **kwargs):
    return await svc.fetch_filtered_cves(user, _app_db(acceptances), AsyncMock(), **kwargs)


def _ids(items) -> set[str]:
    return {i.cve_id for i in items}


SCOPES = [
    pytest.param(_ns_scope(PAYMENTS), True, id="matching"),
    pytest.param(_ns_scope(FOREIGN), False, id="foreign-namespace"),
    pytest.param(_ns_scope(PAYMENTS_B), False, id="same-namespace-other-cluster"),
    pytest.param(_ns_scope(FOREIGN, PAYMENTS), True, id="mixed-targets"),
    pytest.param({"mode": "all", "targets": []}, True, id="all"),
    pytest.param({}, True, id="legacy-global"),
]


@pytest.mark.parametrize("status", [RiskStatus.requested, RiskStatus.approved])
@pytest.mark.parametrize("scope, applies", SCOPES)
async def test_list_applies_only_acceptances_in_scope(sx_stub, status, scope, applies):
    ra = _ra("CVE-KEV-LOW", scope, status=status)

    assert ("CVE-KEV-LOW" in _ids(await _fetch(TEAM, [ra]))) is applies
    assert ("CVE-KEV-LOW" in sx_stub.calls["always_show"]) is applies

    # Without the floor the CVE is visible either way; only the RA metadata differs.
    items = {i.cve_id: i for i in await _fetch(TEAM, [ra], ignore_thresholds=True)}
    item = items["CVE-KEV-LOW"]
    assert item.has_risk_acceptance is applies
    assert item.risk_acceptance_status == (status.value if applies else None)
    assert item.risk_acceptance_id == (str(ra.id) if applies else None)

    expected = {"CVE-KEV-LOW"} if applies else set()
    for risk_status in ("any", status.value):
        assert _ids(await _fetch(TEAM, [ra], ignore_thresholds=True, risk_status=risk_status)) == expected
    other_status = "approved" if status is RiskStatus.requested else "requested"
    assert _ids(await _fetch(TEAM, [ra], ignore_thresholds=True, risk_status=other_status)) == set()


async def test_creator_does_not_widen_foreign_acceptance(sx_stub):
    ra = _ra("CVE-KEV-LOW", _ns_scope(FOREIGN), created_by=TEAM.id)

    assert "CVE-KEV-LOW" not in _ids(await _fetch(TEAM, [ra]))
    items = {i.cve_id: i for i in await _fetch(TEAM, [ra], ignore_thresholds=True)}
    assert items["CVE-KEV-LOW"].has_risk_acceptance is False


@pytest.mark.parametrize("foreign_first", [True, False], ids=["foreign-first", "matching-first"])
async def test_mixed_acceptances_keep_only_matching_ones(sx_stub, foreign_first):
    matching = _ra("CVE-KEV-LOW", _ns_scope(PAYMENTS))
    foreign = _ra("CVE-KEV-LOW", _ns_scope(FOREIGN), status=RiskStatus.requested)
    foreign_other_cve = _ra("CVE-LOW", _ns_scope(FOREIGN))
    acceptances = [foreign, matching] if foreign_first else [matching, foreign]

    items = {i.cve_id: i for i in await _fetch(TEAM, [*acceptances, foreign_other_cve])}

    assert set(items) == {"CVE-KEV-LOW", "CVE-RANSOM"}
    assert items["CVE-KEV-LOW"].risk_acceptance_id == str(matching.id)
    assert items["CVE-KEV-LOW"].risk_acceptance_status == "approved"
    assert sx_stub.calls["always_show"] == {"CVE-KEV-LOW"}


async def test_empty_scopes_return_nothing_even_with_global_acceptance(sx_stub):
    global_ra = _ra("CVE-KEV-LOW", {})

    assert await _fetch(make_current_user(namespaces=[]), [global_ra]) == []

    # Sidebar selection outside the visible scope: nothing to apply, nothing to bypass.
    assert await _fetch(TEAM, [global_ra], cluster="cluster-a", namespace="foreign") == []
    assert sx_stub.calls["namespaces"] == []
    assert sx_stub.calls["always_show"] == set()

    # Image running only outside the visible scope, or nowhere.
    assert await _fetch(TEAM, [global_ra], restrict_namespaces=[FOREIGN]) == []
    assert await _fetch(WILDCARD, [global_ra], restrict_namespaces=[]) == []


@pytest.mark.parametrize("user", [WILDCARD, SEC_TEAM], ids=["wildcard", "sec-team"])
async def test_all_namespace_users_apply_acceptances_by_selected_scope(sx_stub, user):
    ra = _ra("CVE-KEV-LOW", _ns_scope(FOREIGN))

    unscoped = {i.cve_id: i for i in await _fetch(user, [ra])}
    assert sx_stub.calls["source"] == "all"
    assert "CVE-KEV-LOW" in sx_stub.calls["always_show"]
    assert unscoped["CVE-KEV-LOW"].has_risk_acceptance is True

    cluster_wide = {i.cve_id: i for i in await _fetch(user, [ra], cluster="cluster-a")}
    assert "CVE-KEV-LOW" in sx_stub.calls["always_show"]
    assert cluster_wide["CVE-KEV-LOW"].has_risk_acceptance is True

    narrowed = {i.cve_id: i for i in await _fetch(user, [ra], cluster="cluster-a", namespace="payments")}
    assert sx_stub.calls["namespaces"] == [PAYMENTS]
    assert "CVE-KEV-LOW" not in sx_stub.calls["always_show"]
    if user.is_sec_team:
        # Sec team has no floor: still visible, but without the foreign RA label.
        assert narrowed["CVE-KEV-LOW"].has_risk_acceptance is False
    else:
        assert "CVE-KEV-LOW" not in narrowed


async def test_sidebar_narrowing_drops_acceptances_of_other_visible_namespaces(sx_stub):
    user = make_current_user(namespaces=[PAYMENTS, FRONTEND])
    ra = _ra("CVE-KEV-LOW", _ns_scope(FRONTEND))

    assert "CVE-KEV-LOW" in _ids(await _fetch(user, [ra]))
    assert "CVE-KEV-LOW" not in _ids(await _fetch(user, [ra], cluster="cluster-a", namespace="payments"))


async def test_restrict_namespaces_bounds_acceptances(sx_stub):
    ra = _ra("CVE-KEV-LOW", _ns_scope(FOREIGN))

    # Image runs in payments and foreign; the team only sees payments.
    assert "CVE-KEV-LOW" not in _ids(await _fetch(TEAM, [ra], restrict_namespaces=[PAYMENTS, FOREIGN]))
    assert sx_stub.calls["namespaces"] == [PAYMENTS]

    assert "CVE-KEV-LOW" not in _ids(await _fetch(WILDCARD, [ra], restrict_namespaces=[PAYMENTS]))
    assert "CVE-KEV-LOW" in _ids(await _fetch(WILDCARD, [ra], restrict_namespaces=[FOREIGN]))


CROSS_SURFACE = [
    pytest.param(_ns_scope(FOREIGN), {"CVE-RANSOM"}, id="foreign"),
    pytest.param(_ns_scope(PAYMENTS), {"CVE-KEV-LOW", "CVE-RANSOM"}, id="matching"),
]


@pytest.mark.parametrize("scope, expected", CROSS_SURFACE)
async def test_dashboard_list_export_and_images_agree(request, app, mock_app_db, sx_stub, scope, expected):
    from app.services import cve_export_service

    dashboard_sx = request.getfixturevalue("sx_mock")
    dashboard_sx.get_cves_for_namespaces.side_effect = sx_stub.get_cves_for_namespaces
    dashboard_sx.get_all_cves.side_effect = sx_stub.get_all_cves
    dashboard_sx.list_namespaces.side_effect = sx_stub.list_namespaces
    threat_signals.set_threat_signals(SIGNALS)
    acceptances = [_ra("CVE-KEV-LOW", scope)]
    mock_app_db.execute.side_effect = _app_db(acceptances).execute.side_effect
    app.dependency_overrides[get_current_user] = lambda: TEAM
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    dashboard = (await client.get("/api/dashboard")).json()
    assert dashboard["stat_kev_cves"] == len(expected)
    assert dashboard["stat_total_cves"] == len(expected)

    listing = (await client.get("/api/cves", params={"kev_only": "true"})).json()
    assert {i["cve_id"] for i in listing["items"]} == expected
    assert listing["total"] == dashboard["stat_kev_cves"]

    rows = await cve_export_service.load_export_rows(
        TEAM, _app_db(acceptances), AsyncMock(), export_format="excel", include_kev=True, kev_only=True
    )
    assert {r["cve_id"] for r in rows} == expected

    images = await client.get("/api/cves/by-image")
    assert images.status_code == 200
    assert sx_stub.calls["image_members"] == expected
    assert images.json()[0]["total_cves"] == len(expected)


@pytest.mark.parametrize("scope, expected", CROSS_SURFACE)
async def test_team_digest_counts_only_scoped_acceptances(monkeypatch, sx_stub, scope, expected):
    from app.services import team_notifications as team

    async def forbidden():
        raise AssertionError("signal cache must not be read by the team digest")

    monkeypatch.setattr(svc, "get_threat_signals", forbidden)
    monkeypatch.setattr(threat_signals, "get_threat_signals", forbidden)
    monkeypatch.setattr(team, "_remediation_counts", AsyncMock(return_value={}))
    monkeypatch.setattr(team, "_expiring_ra_count", AsyncMock(return_value=0))
    monkeypatch.setattr(team, "TeamDigestStats", lambda **kwargs: kwargs)
    recipient = SimpleNamespace(as_current_user=lambda: TEAM, namespaces=[PAYMENTS])

    stats = await team.build_team_digest_stats(
        _app_db([_ra("CVE-KEV-LOW", scope)]), AsyncMock(), recipient, datetime(2026, 12, 5), {}
    )

    assert stats["visible_cves"] == len(expected)
