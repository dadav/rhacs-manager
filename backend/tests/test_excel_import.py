"""Excel import of risk acceptances: wildcard visibility and auto-approval."""

from datetime import datetime
from io import BytesIO
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from openpyxl import Workbook

from app.deps import get_current_user
from app.exports.excel_generator import TRANSLATIONS
from app.models.risk_acceptance import RiskStatus
from app.routers import exports
from tests.conftest import make_current_user

CVE = "CVE-2026-1"
ROW = {"cve_id": CVE, "justification": "Accepted for a documented reason", "expires_at": datetime(2027, 1, 1)}
URL = "/api/exports/excel/import"


def workbook_file(dates=("2027-01-01",), lang="en", justifications=None):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = TRANSLATIONS[lang]["sheet_data"]
    sheet.append(["CVE-ID", *(column[0] for column in TRANSLATIONS[lang]["columns"][-2:])])
    for index, expiry in enumerate(dates):
        justification = justifications[index] if justifications else ROW["justification"]
        sheet.append([CVE, justification, expiry])
    buffer = BytesIO()
    workbook.save(buffer)
    return {"file": ("import.xlsx", buffer.getvalue())}


FILE = workbook_file()


def _deployment(namespace: str, cluster: str) -> dict:
    return {"deployment_id": f"{cluster}-{namespace}", "cluster_name": cluster, "namespace": namespace}


@pytest.fixture
def import_env(monkeypatch, mock_app_db) -> dict:
    env: dict = {"deployments": [_deployment("payments", "cluster-a")], "queried_pairs": None, "audit": []}

    async def get_affected_deployments(sx_db, cve_id, pairs):
        env["queried_pairs"] = list(pairs)
        return [d for d in env["deployments"] if (d["namespace"], d["cluster_name"]) in set(pairs)]

    async def list_namespaces(sx_db):
        return [{"namespace": d["namespace"], "cluster_name": d["cluster_name"]} for d in env["deployments"]]

    async def log_action(session, user_id, action, entity_type, entity_id=None, details=None):
        env["audit"].append(action)

    monkeypatch.setattr(exports.sx, "get_affected_deployments", get_affected_deployments)
    monkeypatch.setattr(exports.sx, "list_namespaces", list_namespaces)
    monkeypatch.setattr(exports, "log_action", log_action)
    monkeypatch.setattr(exports.sub_svc, "broadcast_subscription_event", AsyncMock())
    mock_app_db.add = MagicMock()
    return env


def _client(app, user) -> httpx.AsyncClient:
    app.dependency_overrides[get_current_user] = lambda: user
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_wildcard_user_import_resolves_all_namespaces(app, import_env):
    user = make_current_user(namespaces=[], has_all_namespaces=True)

    resp = await _client(app, user).post(URL, files=FILE)

    assert resp.status_code == 200
    assert import_env["queried_pairs"] == [("payments", "cluster-a")]
    assert resp.json()["total_valid"] == 1


@pytest.mark.asyncio
async def test_single_namespace_import_is_auto_approved(team_member_client, import_env, mock_app_db):
    resp = await team_member_client.post(URL, params={"confirm": "true"}, files=FILE)

    assert resp.status_code == 200
    assert len(resp.json()["created"]) == 1
    ra = mock_app_db.add.call_args.args[0]
    assert ra.status == RiskStatus.approved
    assert ra.reviewed_at is not None
    assert import_env["audit"] == ["risk_acceptance_imported", "risk_acceptance_auto_approved"]


@pytest.mark.asyncio
async def test_multi_namespace_import_stays_requested(team_member_client, import_env, mock_app_db):
    import_env["deployments"].append(_deployment("frontend", "cluster-b"))

    resp = await team_member_client.post(URL, params={"confirm": "true"}, files=FILE)

    assert resp.status_code == 200
    ra = mock_app_db.add.call_args.args[0]
    assert ra.status == RiskStatus.requested
    assert ra.reviewed_at is None
    assert import_env["audit"] == ["risk_acceptance_imported"]


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
@pytest.mark.parametrize("lang", ["de", "en"])
@pytest.mark.parametrize(
    "dates,error_key",
    [
        (["2027-02-30"], "invalid_expiry"),
        ([0], "invalid_expiry"),
        (["2027-01-01", "2027-03-01"], "conflicting_expiry"),
        (["2027-03-01", "2027-01-01"], "conflicting_expiry"),
        ([None, "2027-01-01"], "conflicting_expiry"),
        (["2027-01-01", None], "conflicting_expiry"),
    ],
)
async def test_invalid_expiry_groups_never_saved(
    team_member_client, import_env, mock_app_db, confirm, lang, dates, error_key
):
    response = await team_member_client.post(
        URL, params={"confirm": confirm, "lang": lang}, files=workbook_file(dates, lang)
    )
    assert response.status_code == 200
    body = response.json()
    message = exports._msg(lang)[error_key]
    if confirm:
        assert body["created"] == []
        assert message in body["failed"][0]["error"]
    else:
        assert body["total_valid"] == 0
        assert body["total_invalid"] == 1
        assert message in body["items"][0]["errors"]
    mock_app_db.add.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
@pytest.mark.parametrize(
    "dates,expected",
    [
        ([None, " "], None),
        (["2027-01-01", datetime(2027, 1, 1)], datetime(2027, 1, 1)),
    ],
)
async def test_matching_expiries_merge(team_member_client, import_env, mock_app_db, confirm, dates, expected):
    response = await team_member_client.post(URL, params={"confirm": confirm}, files=workbook_file(dates))
    assert response.status_code == 200
    if confirm:
        assert len(response.json()["created"]) == 1
        assert mock_app_db.add.call_args.args[0].expires_at == expected
    else:
        assert response.json()["total_valid"] == 1
        assert response.json()["items"][0]["row_count"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
@pytest.mark.parametrize("lang", ["de", "en"])
async def test_existing_scope_conflicts(team_member_client, import_env, mock_app_db, monkeypatch, confirm, lang):
    from app.schemas.risk_acceptance import RiskScope, RiskScopeTarget

    scope = RiskScope(mode="namespace", targets=[RiskScopeTarget(cluster_name="cluster-a", namespace="payments")])
    existing = MagicMock(cve_id=CVE, scope_key=exports.scope_key(scope))
    result = MagicMock()
    result.scalars.return_value.all.return_value = [existing]
    mock_app_db.execute.return_value = result
    monkeypatch.setattr(exports, "load_aliases", AsyncMock(return_value={}))
    response = await team_member_client.post(
        URL, params={"confirm": confirm, "lang": lang}, files=workbook_file(lang=lang)
    )
    body = response.json()
    assert response.status_code == 200
    if confirm:
        assert body["created"] == []
        assert body["failed"][0]["error"] == exports._msg(lang)["duplicate_ra"]
    else:
        assert body["total_valid"] == 0
        assert body["items"][0]["errors"] == [exports._msg(lang)["duplicate_ra"]]
    mock_app_db.add.assert_not_called()
    assert mock_app_db.execute.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
async def test_duplicate_scopes_in_workbook(team_member_client, import_env, mock_app_db, confirm):
    response = await team_member_client.post(
        URL,
        params={"confirm": confirm, "lang": "en"},
        files=workbook_file([None, None], justifications=[ROW["justification"], "Another documented justification"]),
    )
    body = response.json()
    assert response.status_code == 200
    if confirm:
        assert len(body["created"]) == 1
        assert body["failed"][0]["error"] == exports._msg("en")["duplicate_ra"]
        assert mock_app_db.add.call_count == 1
    else:
        assert body["total_valid"] == 1
        assert body["total_invalid"] == 1
        assert body["items"][1]["errors"] == [exports._msg("en")["duplicate_ra"]]
