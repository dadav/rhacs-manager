"""Route tests for the LLM impact analysis (ADR 0016).

Every rejection (disabled integration, missing access, foreign or unaffected
deployment, scope outside the user's pairs) must happen before the LLM is
called. ``llm_service.analyze`` is mocked; its own tests cover the REST API.
"""

from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.auth.middleware import get_current_user
from app.config import settings
from app.i18n import ApiError
from app.schemas.impact_analysis import ImpactAnalysisSections
from tests.conftest import make_current_user

CVE = "CVE-2024-0001"
DEPLOYMENT_ID = "11111111-1111-1111-1111-111111111111"
URL = f"/api/cves/{CVE}/impact-analysis"
SECTIONS = ImpactAnalysisSections(
    summary="Summary", impacts=[], prerequisites=[], recommendations=["Update libfoo to 1.1"], open_questions=[]
)


def _row(namespace: str = "payments", cluster: str = "cluster-a", **overrides) -> dict:
    return {
        "deployment_id": DEPLOYMENT_ID,
        "deployment_name": "payments-api",
        "namespace": namespace,
        "cluster_name": cluster,
        "image_id": "sha256:aaa",
        "image_name": "registry.internal/payments/api:2.0",
        "component_name": "libfoo",
        "component_version": "1.0",
        "fixable": True,
        "fixed_by": "1.1",
        "severity": 3,
        "cvss": 7.5,
        "epss_probability": 0.2,
        **overrides,
    }


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "llm_enabled", True)


@pytest.fixture
def sx_mock():
    with patch("app.routers.cves.sx") as mock_sx:
        mock_sx.list_namespaces = AsyncMock(
            return_value=[
                {"namespace": "payments", "cluster_name": "cluster-a"},
                {"namespace": "payments", "cluster_name": "cluster-b"},
                {"namespace": "other", "cluster_name": "cluster-a"},
            ]
        )
        mock_sx.get_deployment_cve_findings = AsyncMock(return_value=[_row()])
        mock_sx.get_cve_protobuf_data = AsyncMock(return_value=None)
        yield mock_sx


@pytest.fixture
def analyze():
    with patch("app.routers.cves.llm_service.analyze", new=AsyncMock(return_value=(SECTIONS, 1234))) as mock:
        yield mock


def _client(app, user) -> httpx.AsyncClient:
    app.dependency_overrides[get_current_user] = lambda: user
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _queried_pairs(sx_mock) -> list[tuple[str, str]]:
    return sx_mock.get_deployment_cve_findings.await_args.args[3]


async def test_disabled_integration_rejects_before_any_read(team_member_client, sx_mock, analyze):
    resp = await team_member_client.post(URL, json={"deployment_id": DEPLOYMENT_ID})
    assert resp.status_code == 404
    preview = await team_member_client.get(f"{URL}/preview", params={"deployment_id": DEPLOYMENT_ID})
    assert preview.status_code == 404
    sx_mock.get_deployment_cve_findings.assert_not_awaited()
    analyze.assert_not_awaited()


async def test_success_returns_findings_and_analysis(enabled, team_member_client, sx_mock, analyze, mock_sx_db):
    async def check_connection_released(payload, *, language):
        mock_sx_db.close.assert_awaited_once()
        return SECTIONS, 1234

    analyze.side_effect = check_connection_released
    resp = await team_member_client.post(URL, json={"deployment_id": DEPLOYMENT_ID}, headers={"Accept-Language": "en"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["deployment_name"] == "payments-api"
    assert data["namespace"] == "payments"
    assert data["images"] == [
        {"label": "image-1", "image_id": "sha256:aaa", "image_name": "registry.internal/payments/api:2.0"}
    ]
    assert data["findings"][0]["component_name"] == "libfoo"
    assert data["analysis"]["summary"] == "Summary"
    assert data["duration_ms"] == 1234

    payload = analyze.await_args.args[0]
    assert payload == data["transmitted"]
    assert "payments" not in str(payload)
    assert analyze.await_args.kwargs["language"] == "en"
    # Only the user's own pairs are queried, never everything.
    assert sorted(_queried_pairs(sx_mock)) == [("frontend", "cluster-b"), ("payments", "cluster-a")]
    # The description is read for the deployment's own pair only.
    assert sx_mock.get_cve_protobuf_data.await_args.args[2] == [("payments", "cluster-a")]


async def test_preview_never_calls_llm(enabled, team_member_client, sx_mock, analyze):
    resp = await team_member_client.get(f"{URL}/preview", params={"deployment_id": DEPLOYMENT_ID})
    assert resp.status_code == 200
    assert resp.json()["transmitted"]["images"][0]["image"] == "image-1"
    analyze.assert_not_awaited()


async def test_unaffected_or_foreign_deployment_is_rejected(enabled, team_member_client, sx_mock, analyze):
    # Empty findings cover a foreign deployment id, a deployment outside the scope and a fixed CVE.
    sx_mock.get_deployment_cve_findings.return_value = []
    resp = await team_member_client.post(URL, json={"deployment_id": DEPLOYMENT_ID})
    assert resp.status_code == 404
    assert resp.json()["detail"] == ApiError(404, "impact_analysis_not_affected").detail
    analyze.assert_not_awaited()


async def test_scope_narrows_to_selected_cluster_and_namespace(enabled, team_member_client, sx_mock, analyze):
    resp = await team_member_client.post(
        URL, params={"cluster": "cluster-a", "namespace": "payments"}, json={"deployment_id": DEPLOYMENT_ID}
    )
    assert resp.status_code == 200
    assert _queried_pairs(sx_mock) == [("payments", "cluster-a")]


async def test_scope_outside_visibility_never_queries(enabled, team_member_client, sx_mock, analyze):
    resp = await team_member_client.post(URL, params={"cluster": "cluster-z"}, json={"deployment_id": DEPLOYMENT_ID})
    assert resp.status_code == 404
    sx_mock.get_deployment_cve_findings.assert_not_awaited()
    analyze.assert_not_awaited()


async def test_same_namespace_name_on_other_cluster_is_not_visible(enabled, app, sx_mock, analyze):
    user = make_current_user(namespaces=[("payments", "cluster-a")])
    client = _client(app, user)
    resp = await client.post(URL, params={"cluster": "cluster-b"}, json={"deployment_id": DEPLOYMENT_ID})
    assert resp.status_code == 404
    sx_mock.get_deployment_cve_findings.assert_not_awaited()


async def test_user_without_namespaces_is_rejected(enabled, app, sx_mock, analyze):
    client = _client(app, make_current_user(namespaces=[]))
    resp = await client.post(URL, json={"deployment_id": DEPLOYMENT_ID})
    assert resp.status_code == 404
    sx_mock.get_deployment_cve_findings.assert_not_awaited()
    analyze.assert_not_awaited()


async def test_permission_loss_between_preview_and_run(enabled, app, sx_mock, analyze):
    before = _client(app, make_current_user(namespaces=[("payments", "cluster-a")]))
    assert (await before.get(f"{URL}/preview", params={"deployment_id": DEPLOYMENT_ID})).status_code == 200

    after = _client(app, make_current_user(namespaces=[("frontend", "cluster-b")]))
    sx_mock.get_deployment_cve_findings.return_value = []
    resp = await after.post(URL, json={"deployment_id": DEPLOYMENT_ID})
    assert resp.status_code == 404
    assert _queried_pairs(sx_mock) == [("frontend", "cluster-b")]
    analyze.assert_not_awaited()


@pytest.mark.parametrize(
    "user",
    [
        make_current_user(is_sec_team=True, has_all_namespaces=True),
        make_current_user(namespaces=[], has_all_namespaces=True),
    ],
    ids=["sec_team", "wildcard"],
)
async def test_all_namespace_users_query_every_stackrox_namespace(enabled, app, sx_mock, analyze, user):
    client = _client(app, user)
    resp = await client.post(URL, params={"cluster": "cluster-b"}, json={"deployment_id": DEPLOYMENT_ID})
    assert resp.status_code == 200
    assert _queried_pairs(sx_mock) == [("payments", "cluster-b")]


async def test_invalid_deployment_id_is_rejected(enabled, team_member_client, sx_mock, analyze):
    resp = await team_member_client.post(URL, json={"deployment_id": "payments-api"})
    assert resp.status_code == 422
    sx_mock.get_deployment_cve_findings.assert_not_awaited()


async def test_llm_error_is_passed_through_localized(enabled, team_member_client, sx_mock, analyze):
    analyze.side_effect = ApiError(504, "llm_timeout")
    resp = await team_member_client.post(URL, json={"deployment_id": DEPLOYMENT_ID}, headers={"Accept-Language": "en"})
    assert resp.status_code == 504
    assert "Das Sprachmodell hat nicht rechtzeitig geantwortet" in resp.json()["detail"]


async def test_nothing_is_persisted(enabled, team_member_client, sx_mock, analyze, mock_app_db):
    resp = await team_member_client.post(URL, json={"deployment_id": DEPLOYMENT_ID})
    assert resp.status_code == 200
    mock_app_db.add.assert_not_called()
    mock_app_db.commit.assert_not_awaited()
