"""Route-level tests for GET /api/cves and GET /api/cves/{cve_id}."""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest


def _make_cve_row(cve_id: str = "CVE-2024-0001", severity: int = 4) -> dict:
    return {
        "cve_id": cve_id,
        "severity": severity,
        "cvss": 9.8,
        "epss_probability": 0.85,
        "impact_score": 8.5,
        "fixable": True,
        "fixed_by": "2.0.0",
        "affected_images": 1,
        "affected_deployments": 2,
        "first_seen": None,
        "published_on": None,
        "operating_system": "rhel:8",
        "component_names": ["openssl"],
    }


def _make_cve_detail_row(cve_id: str = "CVE-2024-0001") -> dict:
    return {
        **_make_cve_row(cve_id),
        "components": [],
        "affected_deployments_list": [],
    }


@pytest.fixture
def patch_cve_filter():
    """Patch the shared CVE filter core behind GET /api/cves and the image views.

    Tests set ``return_value`` to the filtered, sorted CVE list and read the filter
    keywords from ``call_args``; pagination and page enrichment run for real.
    """
    from app.services.cve_filter_service import _FilteredCves

    mock_fetch = MagicMock(return_value=[])

    async def _filter(*args, **kwargs):
        return _FilteredCves(items=list(mock_fetch(*args, **kwargs)), scope_pairs=[], component_names_loaded=True)

    with (
        patch("app.services.cve_filter_service._filter_cves", side_effect=_filter),
        patch("app.services.cve_filter_service._apply_responsibility_labels", AsyncMock()),
    ):
        yield mock_fetch


@pytest.fixture
def patch_sx():
    """Patch stackrox queries used by CVE detail endpoint."""
    with patch("app.routers.cves.sx") as mock_sx:
        mock_sx.list_namespaces = AsyncMock(return_value=[])
        mock_sx.get_all_cves = AsyncMock(return_value=[])
        mock_sx.get_cve_detail = AsyncMock(return_value=None)
        mock_sx.get_affected_deployments = AsyncMock(return_value=[])
        mock_sx.get_affected_components = AsyncMock(return_value=[])
        mock_sx.get_affected_components_with_origin = AsyncMock(return_value=[])
        mock_sx.get_cve_component_placements = AsyncMock(return_value=[])
        mock_sx.get_cve_origin_ratings = AsyncMock(return_value=[])
        mock_sx.get_cves_grouped_by_image = AsyncMock(return_value=[])
        mock_sx.get_cves_for_image = AsyncMock(return_value=[])
        mock_sx.get_image_namespaces = AsyncMock(return_value=[("payments", "cluster-a")])
        mock_sx.get_cve_protobuf_data = AsyncMock(return_value=None)
        mock_sx.get_cve_protobuf_data_all = AsyncMock(return_value=None)
        mock_sx.get_first_system_occurrence = AsyncMock(return_value=None)
        mock_sx.get_cve_facts = AsyncMock(return_value=None)
        yield mock_sx


@pytest.fixture
def image_candidates(patch_cve_filter):
    """Image views take membership from the canonical /cves set: give them one visible CVE."""
    from app.schemas.cve import CveListItem, SeverityLevel

    patch_cve_filter.return_value = [
        CveListItem(
            cve_id="CVE-2014-0160",
            severity=SeverityLevel.IMPORTANT,
            cvss=7.5,
            epss_probability=0.9,
            impact_score=0.0,
            fixable=True,
            fixed_by=None,
            affected_images=1,
            affected_deployments=1,
            first_seen=None,
        )
    ]
    return patch_cve_filter


# -- GET /api/cves --


async def test_list_cves_returns_200(sec_team_client: httpx.AsyncClient, patch_cve_filter):
    from app.schemas.cve import CveListItem, SeverityLevel

    patch_cve_filter.return_value = [
        CveListItem(
            cve_id="CVE-2024-0001",
            severity=SeverityLevel.CRITICAL,
            cvss=9.8,
            epss_probability=0.85,
            impact_score=8.5,
            fixable=True,
            fixed_by="2.0.0",
            affected_images=1,
            affected_deployments=2,
            first_seen=None,
        ),
    ]
    resp = await sec_team_client.get("/api/cves")
    assert resp.status_code == 200


async def test_list_cves_response_shape(sec_team_client: httpx.AsyncClient, patch_cve_filter):
    from app.schemas.cve import CveListItem, SeverityLevel

    patch_cve_filter.return_value = [
        CveListItem(
            cve_id="CVE-2024-0001",
            severity=SeverityLevel.CRITICAL,
            cvss=9.8,
            epss_probability=0.85,
            impact_score=8.5,
            fixable=True,
            fixed_by="2.0.0",
            affected_images=1,
            affected_deployments=2,
            first_seen=None,
        ),
    ]
    resp = await sec_team_client.get("/api/cves")
    data = resp.json()
    assert "items" in data
    assert "total" in data
    assert "page" in data
    assert "page_size" in data
    assert data["total"] == 1
    item = data["items"][0]
    assert item["cve_id"] == "CVE-2024-0001"
    assert item["severity"] == 4


async def test_list_cves_empty(sec_team_client: httpx.AsyncClient, patch_cve_filter):
    patch_cve_filter.return_value = []
    resp = await sec_team_client.get("/api/cves")
    data = resp.json()
    assert data["total"] == 0
    assert data["items"] == []


async def test_list_cves_forwards_ignore_thresholds(team_member_client: httpx.AsyncClient, patch_cve_filter):
    patch_cve_filter.return_value = []

    resp = await team_member_client.get("/api/cves?ignore_thresholds=true")

    assert resp.status_code == 200
    assert patch_cve_filter.call_args.kwargs["ignore_thresholds"] is True


async def test_list_cves_ignore_thresholds_defaults_false(team_member_client: httpx.AsyncClient, patch_cve_filter):
    patch_cve_filter.return_value = []

    await team_member_client.get("/api/cves")

    assert patch_cve_filter.call_args.kwargs["ignore_thresholds"] is False


async def test_list_cves_pagination(sec_team_client: httpx.AsyncClient, patch_cve_filter):
    from app.schemas.cve import CveListItem, SeverityLevel

    items = [
        CveListItem(
            cve_id=f"CVE-2024-{i:04d}",
            severity=SeverityLevel.MODERATE,
            cvss=5.0,
            epss_probability=0.1,
            impact_score=4.0,
            fixable=False,
            fixed_by=None,
            affected_images=1,
            affected_deployments=1,
            first_seen=None,
        )
        for i in range(5)
    ]
    patch_cve_filter.return_value = items
    resp = await sec_team_client.get("/api/cves?page=1&page_size=2")
    data = resp.json()
    assert data["total"] == 5
    assert len(data["items"]) == 2
    assert data["page"] == 1
    assert data["page_size"] == 2


# -- GET /api/cves/{cve_id} --


async def test_get_cve_detail_404(sec_team_client: httpx.AsyncClient, patch_sx, mock_app_db):
    """Non-existent CVE should return 404."""
    patch_sx.get_cve_detail.return_value = None
    patch_sx.list_namespaces.return_value = []
    resp = await sec_team_client.get("/api/cves/CVE-9999-0001")
    assert resp.status_code == 404


async def test_get_cve_detail_returns_data(sec_team_client: httpx.AsyncClient, patch_sx, mock_app_db):
    """Existing CVE should return 200 with detail fields."""
    cve_row = _make_cve_detail_row("CVE-2024-0001")
    patch_sx.get_cve_detail.return_value = cve_row
    patch_sx.list_namespaces.return_value = [{"namespace": "default", "cluster_name": "cluster-a"}]
    patch_sx.get_affected_deployments.return_value = []
    patch_sx.get_affected_components_with_origin.return_value = []

    resp = await sec_team_client.get("/api/cves/CVE-2024-0001")
    assert resp.status_code == 200
    data = resp.json()
    assert data["cve_id"] == "CVE-2024-0001"
    assert "affected_deployments_list" in data
    assert "components" in data
    assert data["impact_analysis_enabled"] is False


async def test_get_cve_detail_reports_impact_analysis_enabled(sec_team_client, patch_sx, mock_app_db, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "llm_enabled", True)
    patch_sx.get_cve_detail.return_value = _make_cve_detail_row()
    patch_sx.list_namespaces.return_value = [{"namespace": "default", "cluster_name": "cluster-a"}]
    patch_sx.get_affected_deployments.return_value = []
    patch_sx.get_affected_components_with_origin.return_value = []
    resp = await sec_team_client.get("/api/cves/CVE-2024-0001")
    assert resp.status_code == 200
    assert resp.json()["impact_analysis_enabled"] is True


async def test_get_cve_detail_team_member_no_namespaces(app, patch_sx, mock_app_db):
    """Team member with no namespaces should get 404."""
    from app.deps import get_current_user
    from tests.conftest import make_current_user

    empty_user = make_current_user(namespaces=[], has_all_namespaces=False)
    app.dependency_overrides[get_current_user] = lambda: empty_user
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    resp = await client.get("/api/cves/CVE-2024-0001")
    assert resp.status_code == 404


# -- CVE detail visibility and sidebar scope --

_SCOPED_DETAIL_QUERIES = (
    "get_cve_detail",
    "get_affected_deployments",
    "get_affected_components_with_origin",
    "get_cve_component_placements",
    "get_cve_origin_ratings",
    "get_cve_protobuf_data",
)


def _client_for(app, user) -> httpx.AsyncClient:
    from app.deps import get_current_user

    app.dependency_overrides[get_current_user] = lambda: user
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _assert_detail_queries_used(patch_sx, expected: list[tuple[str, str]]) -> None:
    """Every namespace-scoped StackRox read of the detail got exactly ``expected``."""
    for name in _SCOPED_DETAIL_QUERIES:
        mock = getattr(patch_sx, name)
        assert mock.await_count == 1, name
        assert mock.await_args.args[2] == expected, name


def _deployment(namespace: str, cluster: str) -> dict:
    return {
        "deployment_id": f"dep-{namespace}-{cluster}",
        "deployment_name": f"app-{namespace}",
        "namespace": namespace,
        "cluster_name": cluster,
        "image_name": "registry/app:1",
        "image_id": "sha256:abc",
        "first_seen": None,
    }


async def test_get_cve_detail_team_member_reads_only_own_namespaces(app, patch_sx, mock_app_db):
    """Regression: a team member's detail never queries namespaces outside their pairs."""
    from tests.conftest import make_current_user

    user = make_current_user(namespaces=[("payments", "cluster-a")])
    patch_sx.get_cve_detail.return_value = _make_cve_detail_row()

    resp = await _client_for(app, user).get("/api/cves/CVE-2024-0001")

    assert resp.status_code == 200
    _assert_detail_queries_used(patch_sx, [("payments", "cluster-a")])
    patch_sx.list_namespaces.assert_not_awaited()
    patch_sx.get_cve_protobuf_data_all.assert_not_awaited()
    patch_sx.get_first_system_occurrence.assert_not_awaited()


async def test_get_cve_detail_team_member_scope_narrows(team_member_client, patch_sx, mock_app_db):
    patch_sx.get_cve_detail.return_value = _make_cve_detail_row()

    resp = await team_member_client.get("/api/cves/CVE-2024-0001?cluster=cluster-a&namespace=payments")

    assert resp.status_code == 200
    _assert_detail_queries_used(patch_sx, [("payments", "cluster-a")])


async def test_get_cve_detail_scope_without_cve_returns_404(team_member_client, patch_sx, mock_app_db):
    """Scope is allowed, but the CVE is not present there."""
    patch_sx.get_cve_detail.return_value = None

    resp = await team_member_client.get("/api/cves/CVE-2024-0001?namespace=payments&cluster=cluster-a")

    assert resp.status_code == 404
    assert patch_sx.get_cve_detail.await_args.args[2] == [("payments", "cluster-a")]


async def test_get_cve_detail_scope_outside_visibility_returns_404(team_member_client, patch_sx, mock_app_db):
    """A scope the user does not own never widens visibility and never reaches StackRox."""
    patch_sx.get_cve_detail.return_value = _make_cve_detail_row()

    resp = await team_member_client.get("/api/cves/CVE-2024-0001?namespace=secret-ns&cluster=cluster-a")

    assert resp.status_code == 404
    for name in _SCOPED_DETAIL_QUERIES:
        getattr(patch_sx, name).assert_not_awaited()


_SCOPE_MESSAGES = {
    "de": "Diese CVE wurde im ausgewählten Scope nicht gefunden.",
    "en": "This CVE was not found in the selected scope.",
}
_NOT_FOUND_MESSAGES = {"de": "CVE nicht gefunden", "en": "CVE not found"}


@pytest.mark.parametrize("lang", ["de", "en"])
@pytest.mark.parametrize(
    "query,expected_pairs",
    [
        ("?namespace=payments", [("payments", "cluster-a")]),
        ("?cluster=cluster-b", [("frontend", "cluster-b")]),
        ("?namespace=payments&cluster=cluster-a", [("payments", "cluster-a")]),
    ],
    ids=["namespace", "cluster", "combined"],
)
async def test_get_cve_detail_scope_without_cve_names_scope(
    query, expected_pairs, lang, team_member_client, patch_sx, mock_app_db
):
    resp = await team_member_client.get(f"/api/cves/CVE-2024-0001{query}", headers={"Accept-Language": lang})

    assert resp.status_code == 404
    assert resp.json() == {"detail": _SCOPE_MESSAGES[lang]}
    assert patch_sx.get_cve_detail.await_args.args[2] == expected_pairs


@pytest.mark.parametrize("lang", ["de", "en"])
async def test_get_cve_detail_inaccessible_scope_names_scope_without_stackrox(
    lang, team_member_client, patch_sx, mock_app_db
):
    """Missing and inaccessible CVEs look the same; no StackRox read outside the user's pairs."""
    resp = await team_member_client.get(
        "/api/cves/CVE-2024-0001?namespace=secret-ns&cluster=cluster-a", headers={"Accept-Language": lang}
    )

    assert resp.status_code == 404
    assert resp.json() == {"detail": _SCOPE_MESSAGES[lang]}
    patch_sx.get_cve_detail.assert_not_awaited()
    patch_sx.get_cve_facts.assert_not_awaited()
    # The remediation access check (app DB) still runs.
    mock_app_db.execute.assert_awaited()


@pytest.mark.parametrize("lang", ["de", "en"])
@pytest.mark.parametrize("query", ["", "?cluster=&namespace="], ids=["no_scope", "empty_params"])
async def test_get_cve_detail_unscoped_keeps_not_found_message(query, lang, team_member_client, patch_sx, mock_app_db):
    resp = await team_member_client.get(f"/api/cves/CVE-2024-0001{query}", headers={"Accept-Language": lang})

    assert resp.status_code == 404
    assert resp.json() == {"detail": _NOT_FOUND_MESSAGES[lang]}
    assert patch_sx.get_cve_detail.await_args.args[2] == [("payments", "cluster-a"), ("frontend", "cluster-b")]


@pytest.mark.parametrize("is_sec_team", [True, False], ids=["sec_team", "wildcard"])
async def test_get_cve_detail_all_namespaces_user_scope_narrows(is_sec_team, app, patch_sx, mock_app_db):
    from tests.conftest import make_current_user

    user = make_current_user(is_sec_team=is_sec_team, has_all_namespaces=not is_sec_team, namespaces=[])
    patch_sx.list_namespaces.return_value = [
        {"namespace": "payments", "cluster_name": "cluster-a"},
        {"namespace": "payments", "cluster_name": "cluster-b"},
        {"namespace": "frontend", "cluster_name": "cluster-a"},
    ]
    patch_sx.get_cve_detail.return_value = _make_cve_detail_row()
    patch_sx.get_affected_deployments.return_value = [_deployment("payments", "cluster-a")]

    with patch("app.config.settings.default_escalation_email", "sec@example.com"):
        resp = await _client_for(app, user).get("/api/cves/CVE-2024-0001?cluster=cluster-a")

    assert resp.status_code == 200
    _assert_detail_queries_used(patch_sx, [("payments", "cluster-a"), ("frontend", "cluster-a")])
    patch_sx.get_cve_protobuf_data_all.assert_not_awaited()
    patch_sx.get_first_system_occurrence.assert_awaited_once()
    data = resp.json()
    assert [d["namespace"] for d in data["affected_deployments_list"]] == ["payments"]
    # Contact lookup is built from the scoped deployments only (no NamespaceContact rows -> default).
    assert data["contact_emails"] == ["sec@example.com"]


async def test_get_cve_detail_all_namespaces_user_unscoped_uses_global_protobuf(sec_team_client, patch_sx, mock_app_db):
    patch_sx.list_namespaces.return_value = [{"namespace": "payments", "cluster_name": "cluster-a"}]
    patch_sx.get_cve_detail.return_value = _make_cve_detail_row()

    resp = await sec_team_client.get("/api/cves/CVE-2024-0001")

    assert resp.status_code == 200
    patch_sx.get_cve_protobuf_data_all.assert_awaited_once()
    patch_sx.get_cve_protobuf_data.assert_not_awaited()


async def test_get_cve_deployments_team_member_scoped(team_member_client, patch_sx):
    patch_sx.get_affected_deployments.return_value = [_deployment("payments", "cluster-a")]

    resp = await team_member_client.get("/api/cves/CVE-2024-0001/deployments?namespace=payments&cluster=cluster-a")

    assert resp.status_code == 200
    assert [d["namespace"] for d in resp.json()] == ["payments"]
    assert patch_sx.get_affected_deployments.await_args.args[2] == [("payments", "cluster-a")]


async def test_get_cve_deployments_scope_outside_visibility_is_empty(team_member_client, patch_sx):
    resp = await team_member_client.get("/api/cves/CVE-2024-0001/deployments?namespace=secret-ns")

    assert resp.status_code == 200
    assert resp.json() == []
    patch_sx.get_affected_deployments.assert_not_awaited()


# -- Revisit after the fix: CVE no longer affects the visible scope --


def _route_app_db(mock_app_db, *, remediations=(), acceptances=(), escalations=()) -> None:
    """Answer app-DB queries by table: remediation pairs (``.all()``), RAs and escalations (``.scalars()``)."""

    def _result(rows=(), scalar_rows=()) -> MagicMock:
        result = MagicMock()
        result.all.return_value = list(rows)
        result.scalars.return_value.all.return_value = list(scalar_rows)
        result.scalar_one_or_none.return_value = None
        return result

    async def _execute(stmt, *args, **kwargs):
        sql = str(stmt)
        if "FROM remediations" in sql:
            return _result(
                rows=[SimpleNamespace(cve_id="CVE-2024-0001", namespace=n, cluster_name=c) for n, c in remediations]
            )
        if "FROM risk_acceptances" in sql:
            return _result(scalar_rows=acceptances)
        if "FROM escalations" in sql:
            return _result(scalar_rows=escalations)
        return _result()

    mock_app_db.execute.side_effect = _execute


_FACTS = {
    "cve_id": "CVE-2024-0001",
    "severity": 4,
    "cvss": 9.1,
    "epss_probability": 0.4,
    "impact_score": 5.9,
    "published_on": datetime(2024, 1, 2),
}


async def test_get_cve_detail_no_longer_affected_with_visible_remediation(team_member_client, patch_sx, mock_app_db):
    _route_app_db(mock_app_db, remediations=[("payments", "cluster-a")])
    patch_sx.get_cve_facts.return_value = _FACTS

    resp = await team_member_client.get("/api/cves/CVE-2024-0001")

    assert resp.status_code == 200
    data = resp.json()
    assert data["no_longer_affected"] is True
    assert data["severity"] == 4
    assert data["cvss"] == 9.1
    assert data["epss_probability"] == 0.4
    assert data["published_on"].startswith("2024-01-02")
    assert data["affected_deployments_list"] == []
    assert data["components"] == []
    assert data["origin_ratings"] == []
    assert data["affected_deployments"] == 0
    assert data["first_seen"] is None
    assert data["fixed_by"] is None
    # Location-scoped StackRox reads are skipped; the CVE text comes from any row.
    for name in (
        "get_affected_deployments",
        "get_affected_components_with_origin",
        "get_cve_component_placements",
        "get_cve_origin_ratings",
    ):
        getattr(patch_sx, name).assert_not_awaited()
    patch_sx.get_cve_protobuf_data.assert_not_awaited()
    patch_sx.get_cve_protobuf_data_all.assert_awaited_once()
    patch_sx.get_first_system_occurrence.assert_not_awaited()


async def test_get_cve_detail_no_longer_affected_in_selected_scope(team_member_client, patch_sx, mock_app_db):
    _route_app_db(mock_app_db, remediations=[("payments", "cluster-a")])
    patch_sx.get_cve_facts.return_value = _FACTS

    resp = await team_member_client.get("/api/cves/CVE-2024-0001?namespace=payments&cluster=cluster-a")

    assert resp.status_code == 200
    assert resp.json()["no_longer_affected"] is True


async def test_get_cve_detail_no_longer_affected_without_stackrox_rows(team_member_client, patch_sx, mock_app_db):
    _route_app_db(mock_app_db, remediations=[("payments", "cluster-a")])

    resp = await team_member_client.get("/api/cves/CVE-2024-0001")

    assert resp.status_code == 200
    data = resp.json()
    assert data["cve_id"] == "CVE-2024-0001"
    assert data["no_longer_affected"] is True
    assert data["severity"] == 0
    assert data["cvss"] == 0


@pytest.mark.parametrize(
    "remediation_pair,query",
    [
        (("payments", "cluster-x"), ""),
        (("secret-ns", "cluster-a"), ""),
        (("payments", "cluster-a"), "?namespace=frontend&cluster=cluster-b"),
    ],
    ids=["foreign_cluster", "foreign_namespace", "outside_sidebar_scope"],
)
async def test_get_cve_detail_remediation_not_visible_returns_404(
    remediation_pair, query, team_member_client, patch_sx, mock_app_db
):
    _route_app_db(mock_app_db, remediations=[remediation_pair])
    patch_sx.get_cve_facts.return_value = _FACTS

    resp = await team_member_client.get(f"/api/cves/CVE-2024-0001{query}")

    assert resp.status_code == 404
    patch_sx.get_cve_facts.assert_not_awaited()


async def test_get_cve_detail_affected_is_not_flagged(team_member_client, patch_sx, mock_app_db):
    patch_sx.get_cve_detail.return_value = _make_cve_detail_row()

    resp = await team_member_client.get("/api/cves/CVE-2024-0001")

    assert resp.status_code == 200
    assert resp.json()["no_longer_affected"] is False
    patch_sx.get_cve_facts.assert_not_awaited()


async def test_get_cve_detail_no_longer_affected_hides_foreign_workflow(team_member_client, patch_sx, mock_app_db):
    """Without affected locations, other teams' RAs and escalations never leak into the detail."""
    from app.models.risk_acceptance import RiskStatus

    foreign_ra = SimpleNamespace(
        id="ra-1",
        status=RiskStatus.approved,
        scope={"mode": "namespace", "targets": [{"cluster_name": "cluster-x", "namespace": "other"}]},
        created_by="someone-else",
        created_at=datetime(2024, 2, 1),
        reviewed_at=datetime(2024, 2, 2),
    )
    foreign_esc = SimpleNamespace(
        level=1, triggered_at=datetime(2024, 3, 1), namespace="other", cluster_name="cluster-x"
    )
    own_esc = SimpleNamespace(
        level=2, triggered_at=datetime(2024, 3, 2), namespace="payments", cluster_name="cluster-a"
    )
    _route_app_db(
        mock_app_db,
        remediations=[("payments", "cluster-a")],
        acceptances=[foreign_ra],
        escalations=[foreign_esc, own_esc],
    )

    resp = await team_member_client.get("/api/cves/CVE-2024-0001")

    assert resp.status_code == 200
    data = resp.json()
    assert data["has_risk_acceptance"] is False
    assert data["risk_acceptance_id"] is None
    assert data["escalation_level1_at"] is None
    assert data["escalation_level2_at"].startswith("2024-03-02")


async def test_get_cve_detail_affected_hides_foreign_workflow(team_member_client, patch_sx, mock_app_db):
    """A still-affected detail shows only RAs and escalations of the user's own namespaces."""
    from app.models.risk_acceptance import RiskStatus

    foreign_ra = SimpleNamespace(
        id="ra-1",
        status=RiskStatus.approved,
        scope={"mode": "namespace", "targets": [{"cluster_name": "cluster-x", "namespace": "other"}]},
        created_by="someone-else",
        created_at=datetime(2024, 2, 1),
        reviewed_at=datetime(2024, 2, 2),
    )
    foreign_esc = SimpleNamespace(
        level=1, triggered_at=datetime(2024, 3, 1), namespace="other", cluster_name="cluster-x"
    )
    own_esc = SimpleNamespace(
        level=2, triggered_at=datetime(2024, 3, 2), namespace="payments", cluster_name="cluster-a"
    )
    _route_app_db(mock_app_db, acceptances=[foreign_ra], escalations=[foreign_esc, own_esc])
    patch_sx.get_cve_detail.return_value = _make_cve_detail_row()

    resp = await team_member_client.get("/api/cves/CVE-2024-0001")

    assert resp.status_code == 200
    data = resp.json()
    assert data["no_longer_affected"] is False
    assert data["has_risk_acceptance"] is False
    assert data["risk_acceptance_id"] is None
    assert data["escalation_level1_at"] is None
    assert data["escalation_level2_at"].startswith("2024-03-02")


# -- Per-deployment coverage annotations (the frontend workflow completes from these) --


def _route_detail_records(mock_app_db, *, acceptances=(), remediations=()) -> None:
    """Answer the detail's app-DB reads: RAs and Remediation rows (``.scalars()``), everything else empty."""

    def _result(scalar_rows=()) -> MagicMock:
        result = MagicMock()
        result.all.return_value = []
        result.scalars.return_value.all.return_value = list(scalar_rows)
        result.scalar_one_or_none.return_value = None
        return result

    async def _execute(stmt, *args, **kwargs):
        sql = str(stmt)
        if "FROM remediations" in sql:
            return _result(remediations)
        if "FROM risk_acceptances" in sql:
            return _result(acceptances)
        return _result()

    mock_app_db.execute.side_effect = _execute


def _acceptance(ra_id: str, status, scope: dict) -> SimpleNamespace:
    return SimpleNamespace(
        id=ra_id,
        status=status,
        scope=scope,
        created_by="someone-else",
        creator=SimpleNamespace(display_name="Alex"),
        created_at=datetime(2024, 2, 1),
        reviewed_at=None,
    )


def _remediation(namespace: str, cluster: str, status) -> SimpleNamespace:
    return SimpleNamespace(
        cve_id="CVE-2024-0001", namespace=namespace, cluster_name=cluster, responsibility_key="namespace", status=status
    )


def _image_row(deployment_id: str, namespace: str, cluster: str, image_name: str, image_id: str) -> dict:
    return {
        "deployment_id": deployment_id,
        "deployment_name": deployment_id,
        "namespace": namespace,
        "cluster_name": cluster,
        "image_name": image_name,
        "image_id": image_id,
        "first_seen": None,
    }


def _annotations(data: dict) -> list[tuple[str, str, str | None, str | None]]:
    return [
        (d["deployment_id"], d["image_id"], d["risk_acceptance_status"], d["remediation_status"])
        for d in data["affected_deployments_list"]
    ]


async def test_get_cve_detail_unions_acceptance_scopes_per_deployment_row(team_member_client, patch_sx, mock_app_db):
    """Every approved scope counts per row; a deployment-mode RA covers all images of that deployment."""
    from app.models.remediation import RemediationStatus
    from app.models.risk_acceptance import RiskStatus

    deployment_ra = _acceptance(
        "ra-dep",
        RiskStatus.approved,
        {
            "mode": "deployment",
            "targets": [{"cluster_name": "cluster-a", "namespace": "payments", "deployment_id": "dep-api"}],
        },
    )
    image_ra = _acceptance(
        "ra-img",
        RiskStatus.approved,
        {
            "mode": "image",
            "targets": [{"cluster_name": "cluster-b", "namespace": "frontend", "image_name": "registry/web:1"}],
        },
    )
    requested_ra = _acceptance(
        "ra-req",
        RiskStatus.requested,
        {"mode": "namespace", "targets": [{"cluster_name": "cluster-a", "namespace": "payments"}]},
    )
    _route_detail_records(
        mock_app_db,
        acceptances=[
            deployment_ra,
            image_ra,
            requested_ra,
            _acceptance(
                "hidden",
                RiskStatus.requested,
                {"mode": "namespace", "targets": [{"cluster_name": "cluster-c", "namespace": "private"}]},
            ),
        ],
        remediations=[
            _remediation("payments", "cluster-a", RemediationStatus.in_progress),
            # Not an affected pair in scope: never attached to a row.
            _remediation("other", "cluster-x", RemediationStatus.resolved),
        ],
    )
    patch_sx.get_cve_detail.return_value = _make_cve_detail_row()
    patch_sx.get_affected_deployments.return_value = [
        _image_row("dep-api", "payments", "cluster-a", "registry/api:1", "sha256:api"),
        _image_row("dep-api", "payments", "cluster-a", "registry/sidecar:1", "sha256:sidecar"),
        _image_row("dep-web", "frontend", "cluster-b", "registry/web:1", "sha256:web"),
        _image_row("dep-worker", "payments", "cluster-a", "registry/worker:1", "sha256:worker"),
    ]

    resp = await team_member_client.get("/api/cves/CVE-2024-0001")

    assert resp.status_code == 200
    data = resp.json()
    assert data["risk_acceptance_status"] == "approved"
    assert data["risk_acceptance_id"] == "ra-dep"
    visible = data["active_risk_acceptances"]
    assert [(row["id"], row["status"]) for row in visible] == [
        ("ra-dep", "approved"),
        ("ra-img", "approved"),
        ("ra-req", "requested"),
    ]
    assert visible[0]["created_by"] == "someone-else"
    assert visible[0]["created_by_name"] == "Alex"
    assert visible[0]["scope"]["targets"][0]["deployment_id"] == "dep-api"
    assert _annotations(data) == [
        ("dep-api", "sha256:api", "approved", "in_progress"),
        ("dep-api", "sha256:sidecar", "approved", "in_progress"),
        ("dep-web", "sha256:web", "approved", None),
        ("dep-worker", "sha256:worker", "requested", "in_progress"),
    ]


async def test_get_cve_detail_image_acceptance_leaves_other_images_uncovered(team_member_client, patch_sx, mock_app_db):
    """An image-mode RA covers only its image, even inside the same deployment."""
    from app.models.risk_acceptance import RiskStatus

    image_ra = _acceptance(
        "ra-img",
        RiskStatus.approved,
        {
            "mode": "image",
            "targets": [{"cluster_name": "cluster-a", "namespace": "payments", "image_name": "registry/api:1"}],
        },
    )
    _route_detail_records(mock_app_db, acceptances=[image_ra])
    patch_sx.get_cve_detail.return_value = _make_cve_detail_row()
    patch_sx.get_affected_deployments.return_value = [
        _image_row("dep-api", "payments", "cluster-a", "registry/api:1", "sha256:api"),
        _image_row("dep-api", "payments", "cluster-a", "registry/sidecar:1", "sha256:sidecar"),
    ]

    resp = await team_member_client.get("/api/cves/CVE-2024-0001")

    assert resp.status_code == 200
    assert _annotations(resp.json()) == [
        ("dep-api", "sha256:api", "approved", None),
        ("dep-api", "sha256:sidecar", None, None),
    ]


async def test_get_cve_detail_remediation_annotation_matches_exact_pair(app, patch_sx, mock_app_db):
    """A remediation annotates only rows of its own (namespace, cluster), never the same name on another cluster."""
    from app.models.remediation import RemediationStatus
    from app.models.risk_acceptance import RiskStatus
    from tests.conftest import make_current_user

    user = make_current_user(is_sec_team=True, has_all_namespaces=True, namespaces=[])
    patch_sx.list_namespaces.return_value = [
        {"namespace": "payments", "cluster_name": "cluster-a"},
        {"namespace": "payments", "cluster_name": "cluster-b"},
        {"namespace": "frontend", "cluster_name": "cluster-a"},
    ]
    namespace_ra = _acceptance(
        "ra-ns",
        RiskStatus.approved,
        {"mode": "namespace", "targets": [{"cluster_name": "cluster-a", "namespace": "frontend"}]},
    )
    _route_detail_records(
        mock_app_db,
        acceptances=[namespace_ra],
        remediations=[_remediation("payments", "cluster-a", RemediationStatus.resolved)],
    )
    patch_sx.get_cve_detail.return_value = _make_cve_detail_row()
    patch_sx.get_affected_deployments.return_value = [
        _image_row("dep-a", "payments", "cluster-a", "registry/app:1", "sha256:app"),
        _image_row("dep-b", "payments", "cluster-b", "registry/app:1", "sha256:app"),
        _image_row("dep-f", "frontend", "cluster-a", "registry/app:1", "sha256:app"),
    ]

    resp = await _client_for(app, user).get("/api/cves/CVE-2024-0001")

    assert resp.status_code == 200
    assert _annotations(resp.json()) == [
        ("dep-a", "sha256:app", None, "resolved"),
        ("dep-b", "sha256:app", None, None),
        ("dep-f", "sha256:app", "approved", None),
    ]


# -- origin (vulnerability feed, ACS 4.11.6+) --


async def test_list_cves_forwards_origin(sec_team_client: httpx.AsyncClient, patch_cve_filter):
    from app.schemas.cve import VulnOrigin

    patch_cve_filter.return_value = []

    resp = await sec_team_client.get("/api/cves?origin=debian")

    assert resp.status_code == 200
    assert patch_cve_filter.call_args.kwargs["origin"] is VulnOrigin.DEBIAN


async def test_list_cves_rejects_unknown_origin(sec_team_client: httpx.AsyncClient, patch_cve_filter):
    patch_cve_filter.return_value = []

    resp = await sec_team_client.get("/api/cves?origin=bogus")

    assert resp.status_code == 422
    patch_cve_filter.assert_not_called()


async def test_get_cve_detail_includes_origins(sec_team_client: httpx.AsyncClient, patch_sx, mock_app_db):
    patch_sx.get_cve_detail.return_value = {**_make_cve_detail_row("CVE-2024-0001"), "origin_codes": [7, 4]}
    patch_sx.list_namespaces.return_value = [{"namespace": "default", "cluster_name": "cluster-a"}]
    patch_sx.get_affected_components_with_origin.return_value = [
        {
            "component_name": "openssl",
            "component_version": "3.0.1",
            "fixable": True,
            "fixed_by": "3.0.2",
            "origin_code": 4,
        },
        {
            "component_name": "openssl",
            "component_version": "3.0.1",
            "fixable": True,
            "fixed_by": "3.0.2",
            "origin_code": None,
        },
    ]
    patch_sx.get_cve_origin_ratings.return_value = [
        {"origin_code": 4, "severity": 4, "cvss": 9.8, "components": 1},
        {"origin_code": 7, "severity": 2, "cvss": 5.5, "components": 1},
        {"origin_code": None, "severity": 3, "cvss": 7.0, "components": 2},
    ]

    resp = await sec_team_client.get("/api/cves/CVE-2024-0001")

    assert resp.status_code == 200
    data = resp.json()
    assert data["origins"] == ["debian", "red_hat"]
    assert [c["origin"] for c in data["components"]] == ["debian", None]
    assert data["origin_ratings"] == [
        {"origin": "debian", "severity": 4, "cvss": 9.8, "components": 1},
        {"origin": "red_hat", "severity": 2, "cvss": 5.5, "components": 1},
        {"origin": None, "severity": 3, "cvss": 7.0, "components": 2},
    ]
    # Detail uses the origin-aware component query; exports keep the deduplicated one.
    patch_sx.get_affected_components.assert_not_called()


async def test_list_cves_by_image_forwards_origin(
    sec_team_client: httpx.AsyncClient, patch_sx, mock_app_db, image_candidates
):
    resp = await sec_team_client.get("/api/cves/by-image?origin=ubuntu")

    assert resp.status_code == 200
    assert patch_sx.get_cves_grouped_by_image.call_args.kwargs["origin"] == "ubuntu"


async def test_list_cves_for_image_forwards_origin(
    sec_team_client: httpx.AsyncClient, patch_sx, mock_app_db, image_candidates
):
    resp = await sec_team_client.get("/api/cves/by-image/sha256:abc/cves?origin=osv")

    assert resp.status_code == 200
    assert patch_sx.get_cves_for_image.call_args.kwargs["origin"] == "osv"


async def test_list_cves_by_image_without_origin_passes_none(
    sec_team_client: httpx.AsyncClient, patch_sx, mock_app_db, image_candidates
):
    resp = await sec_team_client.get("/api/cves/by-image")

    assert resp.status_code == 200
    assert patch_sx.get_cves_grouped_by_image.call_args.kwargs["origin"] is None


async def test_get_cve_detail_returns_component_placements(team_member_client, patch_sx):
    patch_sx.get_cve_detail.return_value = _make_cve_detail_row()
    placement = {
        "image_name": "registry/app:1",
        "image_id": "image-1",
        "component_name": "org.yaml:snakeyaml",
        "component_version": "1.16",
        "source": "java",
        "location": "camunda/javaagent/jmx_prometheus_javaagent.jar",
        "embedded_in": "jmx_prometheus_javaagent.jar",
        "fixable": True,
        "fixed_by": "2.0",
        "cves_at_location": 8,
    }
    patch_sx.get_cve_component_placements.return_value = [placement]
    response = await team_member_client.get("/api/cves/CVE-2024-0001")
    assert response.status_code == 200
    assert response.json()["component_placements"] == [placement]
    assert response.json()["components"] == []


async def test_escalation_locations_stop_for_approved_risk_outside_visible_scope(
    team_member_client, patch_sx, mock_app_db
):
    from app.models.risk_acceptance import RiskStatus

    patch_sx.get_cve_detail.return_value = _make_cve_detail_row()
    patch_sx.get_affected_deployments.return_value = [_deployment("payments", "cluster-a")]
    foreign = SimpleNamespace(
        status=RiskStatus.approved,
        created_by="foreign",
        scope={"mode": "namespace", "targets": [{"namespace": "other", "cluster_name": "elsewhere"}]},
    )
    _route_app_db(mock_app_db, acceptances=[foreign])
    response = await team_member_client.get("/api/cves/CVE-2024-0001")
    assert response.status_code == 200
    data = response.json()
    assert data["has_risk_acceptance"] is False
    assert data["active_risk_acceptances"] == []
    assert data["escalation_locations"] == [
        {
            "cluster_name": "cluster-a",
            "namespace": "payments",
            "level": 0,
            "triggered_at": None,
            "next_level": None,
            "next_level_at": None,
            "stopped_reason": "risk_accepted",
        }
    ]


async def test_escalation_locations_include_only_visible_affected_pairs(team_member_client, patch_sx, mock_app_db):
    patch_sx.get_cve_detail.return_value = {**_make_cve_detail_row(), "first_seen": datetime(2026, 1, 1)}
    patch_sx.get_affected_deployments.return_value = [
        {**_deployment("payments", "cluster-a"), "first_seen": datetime(2026, 1, 3)},
    ]
    from app.models.escalation import Escalation
    from app.models.global_settings import GlobalSettings

    async def execute(statement):
        result = MagicMock()
        result.scalar_one_or_none.return_value = None
        result.scalars.return_value.all.return_value = []
        entity = statement.column_descriptions[0]["entity"]
        if entity is GlobalSettings:
            result.scalar_one_or_none.return_value = SimpleNamespace(escalation_rules=[{"days_to_level2": 14}])
        elif entity is Escalation:
            result.scalars.return_value.all.return_value = [
                SimpleNamespace(
                    cluster_name="cluster-a", namespace="payments", level=1, triggered_at=datetime(2026, 1, 10)
                ),
                SimpleNamespace(cluster_name="hidden", namespace="secret", level=3, triggered_at=datetime(2026, 1, 5)),
            ]
        return result

    mock_app_db.execute.side_effect = execute
    response = await team_member_client.get("/api/cves/CVE-2024-0001")
    assert response.status_code == 200
    assert response.json()["escalation_locations"] == [
        {
            "cluster_name": "cluster-a",
            "namespace": "payments",
            "level": 1,
            "triggered_at": "2026-01-10T00:00:00",
            "next_level": 2,
            "next_level_at": "2026-01-17T00:00:00",
            "stopped_reason": None,
        }
    ]


@pytest.mark.parametrize(
    "path,query_name",
    [("/api/cves/by-image", "get_cves_grouped_by_image"), ("/api/cves/by-image/sha256:abc/cves", "get_cves_for_image")],
)
async def test_image_search_resolves_aliases_without_changing_scope(
    team_member_client, patch_sx, mock_app_db, image_candidates, path, query_name
):
    from app.models.cve_alias import CveAlias

    async def execute(statement):
        result = MagicMock()
        result.scalar_one_or_none.return_value = None
        result.__iter__ = lambda self: iter([])
        result.scalars.return_value.all.return_value = (
            [CveAlias(cve_id="CVE-2014-0160", aliases=["Heartbleed"])] if "FROM cve_aliases" in str(statement) else []
        )
        return result

    mock_app_db.execute.side_effect = execute
    response = await team_member_client.get(
        path, params={"search": "HEART", "namespace": "payments", "cluster": "cluster-a"}
    )
    assert response.status_code == 200
    call = getattr(patch_sx, query_name).call_args
    assert call.kwargs["alias_cve_ids"] == ["CVE-2014-0160"]
    assert call.kwargs["search"] == "HEART"
    assert [("payments", "cluster-a")] in call.args


async def test_detail_returns_aliases_to_regular_readers(team_member_client, patch_sx, mock_app_db):
    from app.models.cve_alias import CveAlias

    patch_sx.get_cve_detail.return_value = _make_cve_detail_row()
    default_result = mock_app_db.execute.return_value

    async def execute(statement):
        if "FROM cve_aliases" not in str(statement):
            return default_result
        result = MagicMock()
        result.scalars.return_value.all.return_value = [CveAlias(cve_id="CVE-2024-0001", aliases=["Heartbleed"])]
        return result

    mock_app_db.execute.side_effect = execute
    response = await team_member_client.get("/api/cves/CVE-2024-0001")
    assert response.status_code == 200
    assert response.json()["aliases"] == ["Heartbleed"]


# -- Contact email locations (tooltip data for the detail contact row) --


def _contact(namespace: str, cluster: str, email: str) -> SimpleNamespace:
    return SimpleNamespace(namespace=namespace, cluster_name=cluster, escalation_email=email)


def _route_contacts(mock_app_db, *, contacts=(), suppression_rules=()) -> list[str]:
    """Answer NamespaceContact and SuppressionRule reads; returns the SQL of contact queries."""
    contact_queries: list[str] = []

    async def _execute(stmt, *args, **kwargs):
        sql = str(stmt)
        result = MagicMock()
        result.all.return_value = []
        result.scalar_one_or_none.return_value = None
        result.scalars.return_value.all.return_value = []
        if "FROM namespace_contacts" in sql:
            contact_queries.append(sql)
            result.scalars.return_value.all.return_value = list(contacts)
        elif "FROM suppression_rules" in sql:
            result.scalars.return_value.all.return_value = list(suppression_rules)
        return result

    mock_app_db.execute.side_effect = _execute
    return contact_queries


def _all_namespaces_user(is_sec_team: bool = True):
    from tests.conftest import make_current_user

    return make_current_user(is_sec_team=is_sec_team, has_all_namespaces=not is_sec_team, namespaces=[])


def _loc(cluster: str, namespace: str) -> dict:
    return {"cluster_name": cluster, "namespace": namespace}


async def _detail_contacts(app, patch_sx, user, query: str = "", default_email: str = "sec@example.com") -> dict:
    patch_sx.get_cve_detail.return_value = _make_cve_detail_row()
    if not patch_sx.list_namespaces.return_value:
        patch_sx.list_namespaces.return_value = [{"namespace": "payments", "cluster_name": "cluster-a"}]
    with patch("app.config.settings.default_escalation_email", default_email):
        resp = await _client_for(app, user).get(f"/api/cves/CVE-2024-0001{query}")
    assert resp.status_code == 200
    return resp.json()


@pytest.mark.parametrize("is_sec_team", [True, False], ids=["sec_team", "wildcard"])
async def test_contact_locations_many_pairs_to_one_email_sorted(is_sec_team, app, patch_sx, mock_app_db):
    """Same namespace on two clusters stays two pairs; duplicate deployments collapse; pairs sort by cluster."""
    _route_contacts(
        mock_app_db,
        contacts=[
            _contact("payments", "cluster-b", "team@example.com"),
            _contact("payments", "cluster-a", "team@example.com"),
            _contact("api", "cluster-b", "team@example.com"),
            _contact("frontend", "cluster-a", "alpha@example.com"),
        ],
    )
    patch_sx.get_affected_deployments.return_value = [
        _deployment("payments", "cluster-b"),
        _deployment("payments", "cluster-a"),
        {**_deployment("payments", "cluster-a"), "deployment_id": "dep-second"},
        _deployment("api", "cluster-b"),
        _deployment("frontend", "cluster-a"),
    ]

    data = await _detail_contacts(app, patch_sx, _all_namespaces_user(is_sec_team))

    assert data["contact_email_locations"] == {
        "alpha@example.com": [_loc("cluster-a", "frontend")],
        "team@example.com": [
            _loc("cluster-a", "payments"),
            _loc("cluster-b", "api"),
            _loc("cluster-b", "payments"),
        ],
    }
    assert list(data["contact_email_locations"]) == ["alpha@example.com", "team@example.com"]
    assert data["contact_emails"] == ["alpha@example.com", "team@example.com"]


async def test_contact_locations_default_covers_only_pairs_without_row(app, patch_sx, mock_app_db):
    _route_contacts(mock_app_db, contacts=[_contact("payments", "cluster-a", "team@example.com")])
    patch_sx.get_affected_deployments.return_value = [
        _deployment("payments", "cluster-a"),
        _deployment("payments", "cluster-b"),
        _deployment("frontend", "cluster-a"),
    ]

    data = await _detail_contacts(app, patch_sx, _all_namespaces_user())

    assert data["contact_email_locations"] == {
        "sec@example.com": [_loc("cluster-a", "frontend"), _loc("cluster-b", "payments")],
        "team@example.com": [_loc("cluster-a", "payments")],
    }
    assert data["contact_emails"] == ["sec@example.com", "team@example.com"]


async def test_contact_locations_merges_explicit_and_default_same_address(app, patch_sx, mock_app_db):
    _route_contacts(mock_app_db, contacts=[_contact("payments", "cluster-b", "sec@example.com")])
    patch_sx.get_affected_deployments.return_value = [
        _deployment("payments", "cluster-b"),
        _deployment("frontend", "cluster-a"),
    ]

    data = await _detail_contacts(app, patch_sx, _all_namespaces_user())

    assert data["contact_email_locations"] == {
        "sec@example.com": [_loc("cluster-a", "frontend"), _loc("cluster-b", "payments")],
    }
    assert data["contact_emails"] == ["sec@example.com"]


async def test_contact_locations_without_default_omits_uncovered_pairs(app, patch_sx, mock_app_db):
    _route_contacts(mock_app_db, contacts=[_contact("payments", "cluster-a", "team@example.com")])
    patch_sx.get_affected_deployments.return_value = [
        _deployment("payments", "cluster-a"),
        _deployment("frontend", "cluster-a"),
    ]

    data = await _detail_contacts(app, patch_sx, _all_namespaces_user(), default_email="")

    assert data["contact_email_locations"] == {"team@example.com": [_loc("cluster-a", "payments")]}
    assert data["contact_emails"] == ["team@example.com"]


async def test_contact_locations_empty_contact_row_blocks_default(app, patch_sx, mock_app_db):
    """An explicit row with an empty email covers its pair but contributes no address."""
    _route_contacts(mock_app_db, contacts=[_contact("payments", "cluster-a", "")])
    patch_sx.get_affected_deployments.return_value = [
        _deployment("payments", "cluster-a"),
        _deployment("frontend", "cluster-a"),
    ]

    data = await _detail_contacts(app, patch_sx, _all_namespaces_user())

    assert data["contact_email_locations"] == {"sec@example.com": [_loc("cluster-a", "frontend")]}
    assert data["contact_emails"] == ["sec@example.com"]


async def test_contact_locations_only_empty_contact_rows_yield_nothing(app, patch_sx, mock_app_db):
    _route_contacts(mock_app_db, contacts=[_contact("payments", "cluster-a", "")])
    patch_sx.get_affected_deployments.return_value = [_deployment("payments", "cluster-a")]

    data = await _detail_contacts(app, patch_sx, _all_namespaces_user())

    assert data["contact_email_locations"] == {}
    assert data["contact_emails"] == []


async def test_contact_locations_include_suppressed_deployments(app, patch_sx, mock_app_db):
    from app.models.suppression_rule import SuppressionType

    rule = SimpleNamespace(
        type=SuppressionType.cve,
        cve_id="CVE-2024-0001",
        scope={"mode": "namespace", "targets": [_loc("cluster-a", "payments")]},
    )
    _route_contacts(
        mock_app_db,
        contacts=[_contact("payments", "cluster-a", "team@example.com")],
        suppression_rules=[rule],
    )
    patch_sx.get_affected_deployments.return_value = [_deployment("payments", "cluster-a")]

    data = await _detail_contacts(app, patch_sx, _all_namespaces_user())

    assert data["affected_deployments_list"][0]["is_suppressed"] is True
    assert data["contact_email_locations"] == {"team@example.com": [_loc("cluster-a", "payments")]}


async def test_contact_locations_skip_deployments_missing_namespace_or_cluster(app, patch_sx, mock_app_db):
    contact_queries = _route_contacts(mock_app_db)
    patch_sx.get_affected_deployments.return_value = [_deployment("", "cluster-a"), _deployment("payments", "")]

    data = await _detail_contacts(app, patch_sx, _all_namespaces_user())

    assert data["contact_email_locations"] == {}
    assert data["contact_emails"] == []
    assert contact_queries == []


async def test_contact_locations_follow_sidebar_scope(app, patch_sx, mock_app_db):
    """Only the scoped deployments reach the mapping; the scope is applied to every StackRox read."""
    _route_contacts(
        mock_app_db,
        contacts=[
            _contact("payments", "cluster-a", "team@example.com"),
            # Outside the scoped deployments: never listed even if the DB returned it.
            _contact("payments", "cluster-b", "other@example.com"),
        ],
    )
    patch_sx.list_namespaces.return_value = [
        {"namespace": "payments", "cluster_name": "cluster-a"},
        {"namespace": "payments", "cluster_name": "cluster-b"},
    ]
    patch_sx.get_affected_deployments.return_value = [_deployment("payments", "cluster-a")]

    data = await _detail_contacts(app, patch_sx, _all_namespaces_user(), query="?cluster=cluster-a")

    assert patch_sx.get_affected_deployments.await_args.args[2] == [("payments", "cluster-a")]
    assert data["contact_email_locations"] == {"team@example.com": [_loc("cluster-a", "payments")]}
    assert data["contact_emails"] == ["team@example.com"]


async def test_contact_locations_hidden_from_regular_users(team_member_client, patch_sx, mock_app_db):
    contact_queries = _route_contacts(mock_app_db, contacts=[_contact("payments", "cluster-a", "team@example.com")])
    patch_sx.get_cve_detail.return_value = _make_cve_detail_row()
    patch_sx.get_affected_deployments.return_value = [_deployment("payments", "cluster-a")]

    with patch("app.config.settings.default_escalation_email", "sec@example.com"):
        resp = await team_member_client.get("/api/cves/CVE-2024-0001")

    assert resp.status_code == 200
    assert resp.json()["contact_email_locations"] == {}
    assert resp.json()["contact_emails"] == []
    assert contact_queries == []


async def test_contact_locations_empty_without_affected_deployments(app, patch_sx, mock_app_db):
    contact_queries = _route_contacts(mock_app_db, contacts=[_contact("payments", "cluster-a", "team@example.com")])
    patch_sx.get_affected_deployments.return_value = []

    data = await _detail_contacts(app, patch_sx, _all_namespaces_user())

    assert data["contact_email_locations"] == {}
    assert data["contact_emails"] == []
    assert contact_queries == []


async def test_contact_locations_empty_when_no_longer_affected(app, patch_sx, mock_app_db):
    _route_app_db(mock_app_db, remediations=[("payments", "cluster-a")])
    patch_sx.list_namespaces.return_value = [{"namespace": "payments", "cluster_name": "cluster-a"}]
    patch_sx.get_cve_detail.return_value = None
    patch_sx.get_cve_facts.return_value = _FACTS

    with patch("app.config.settings.default_escalation_email", "sec@example.com"):
        resp = await _client_for(app, _all_namespaces_user()).get("/api/cves/CVE-2024-0001")

    assert resp.status_code == 200
    data = resp.json()
    assert data["no_longer_affected"] is True
    assert data["contact_email_locations"] == {}
    assert data["contact_emails"] == []


# -- threat signals on CVE detail and image views --


async def test_cve_detail_carries_threat_signals_and_unknown(team_member_client, patch_sx):
    import time

    from app.stackrox import threat_signals

    patch_sx.get_cve_detail.return_value = _make_cve_detail_row()
    threat_signals.set_threat_signals([{"cve_id": "CVE-2024-0001", "is_kev": True, "known_ransomware_campaign": False}])
    flagged = (await team_member_client.get("/api/cves/CVE-2024-0001")).json()
    assert (flagged["is_kev"], flagged["known_ransomware_campaign"]) == (True, False)

    threat_signals.set_threat_signals([])
    unknown = (await team_member_client.get("/api/cves/CVE-2024-0001")).json()
    assert (unknown["is_kev"], unknown["known_ransomware_campaign"]) == (None, None)

    threat_signals.reset_threat_signals()
    threat_signals._last_failed_at = time.monotonic()
    assert (await team_member_client.get("/api/cves/CVE-2024-0001")).status_code == 503


async def test_image_cves_take_canonical_set_of_image_namespaces(team_member_client, patch_sx, image_candidates):
    from app.stackrox import threat_signals

    threat_signals.set_threat_signals([{"cve_id": "CVE-2014-0160", "is_kev": True, "known_ransomware_campaign": None}])
    patch_sx.get_cves_for_image.return_value = [
        {
            "cve_id": "CVE-2014-0160",
            "severity": 3,
            "cvss": 7.5,
            "epss_probability": 0.9,
            "impact_score": 0.0,
            "fixable": True,
            "fixed_by": None,
            "affected_deployments": 1,
        }
    ]

    resp = await team_member_client.get("/api/cves/by-image/sha256:abc/cves", params={"kev_only": "true"})

    assert resp.status_code == 200
    assert [(c["cve_id"], c["is_kev"]) for c in resp.json()] == [("CVE-2014-0160", True)]
    fetch_kwargs = image_candidates.call_args.kwargs
    assert fetch_kwargs["restrict_namespaces"] == [("payments", "cluster-a")]
    assert (fetch_kwargs["include_kev"], fetch_kwargs["kev_only"]) == (True, True)
    assert patch_sx.get_cves_for_image.call_args.kwargs["allowed_cve_ids"] == ["CVE-2014-0160"]


@pytest.mark.parametrize(
    "path,query_name",
    [("/api/cves/by-image", "get_cves_grouped_by_image"), ("/api/cves/by-image/sha256:abc/cves", "get_cves_for_image")],
)
async def test_image_views_return_empty_for_empty_canonical_set(
    team_member_client, patch_sx, patch_cve_filter, path, query_name
):
    patch_cve_filter.return_value = []

    resp = await team_member_client.get(path, params={"ransomware_only": "true"})

    assert resp.status_code == 200 and resp.json() == []
    getattr(patch_sx, query_name).assert_not_called()
    assert patch_cve_filter.call_args.kwargs["ransomware_only"] is True


async def test_image_cves_for_unknown_image_skip_canonical_lookup(team_member_client, patch_sx, patch_cve_filter):
    patch_sx.get_image_namespaces.return_value = []

    resp = await team_member_client.get("/api/cves/by-image/sha256:gone/cves")

    assert resp.status_code == 200 and resp.json() == []
    patch_cve_filter.assert_not_called()
