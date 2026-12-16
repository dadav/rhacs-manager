"""Route tests for CVE filtering without changing risk-acceptance visibility."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import JSON, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.deps import get_app_db, get_current_user
from app.models.cve_alias import CveAlias
from app.models.risk_acceptance import RiskAcceptance, RiskAcceptanceComment, RiskStatus
from app.models.user import User, UserRole
from app.routers import risk_acceptances
from app.schemas.risk_acceptance import RiskScope
from app.services.risk_acceptance_service import scope_key


@pytest.fixture
async def store(app, team_member_user, monkeypatch):
    monkeypatch.setattr(RiskAcceptance.__table__.c.scope, "type", JSON())
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        for model in (CveAlias, User, RiskAcceptance, RiskAcceptanceComment):
            await connection.run_sync(model.__table__.create)

    now = datetime.now(UTC).replace(tzinfo=None)
    rows = [
        ("matching", "CVE-2024-0001", "approved", "payments", "cluster-a", "other"),
        ("other_cve", "CVE-2024-0002", "approved", "payments", "cluster-a", "other"),
        ("requested", "CVE-2024-0001", "requested", "frontend", "cluster-b", "other"),
        ("hidden", "CVE-2024-0001", "approved", "payments", "cluster-b", "other"),
        ("own", "CVE-2024-0001", "approved", "private", "cluster-c", team_member_user.id),
    ]
    ids = {name: uuid4() for name, *_ in rows}
    async with session_factory() as session:
        session.add_all(
            [
                User(id=user_id, username=user_id, email=f"{user_id}@example.com", role=UserRole.team_member)
                for user_id in (team_member_user.id, "other")
            ]
        )
        await session.flush()
        for name, cve_id, status, namespace, cluster, creator in rows:
            session.add(
                RiskAcceptance(
                    id=ids[name],
                    cve_id=cve_id,
                    status=RiskStatus[status],
                    justification="Accepted test risk",
                    scope={"mode": "namespace", "targets": [{"namespace": namespace, "cluster_name": cluster}]},
                    scope_key=name,
                    created_by=creator,
                    created_at=now,
                )
            )
        await session.flush()
        session.add(
            RiskAcceptanceComment(
                risk_acceptance_id=ids["matching"],
                user_id=team_member_user.id,
                message="Existing comment",
            )
        )
        await session.commit()

    async def override_app_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_app_db] = override_app_db
    app.dependency_overrides[get_current_user] = lambda: team_member_user
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield client, {name: str(value) for name, value in ids.items()}
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({}, {"matching", "other_cve", "requested", "own"}),
        ({"cve_id": "CVE-2024-0001"}, {"matching", "requested", "own"}),
        ({"cve_id": "CVE-2024-0001", "status": "approved"}, {"matching", "own"}),
        ({"cve_id": "CVE-2024-0001", "cluster": "cluster-b", "namespace": "frontend"}, {"requested"}),
        ({"cve_id": "CVE-2024-0001", "cluster": "cluster-b", "namespace": "payments"}, set()),
        ({"cve_id": "CVE-2024-9999"}, set()),
        ({"cve_id": ""}, set()),
    ],
)
async def test_cve_filter_preserves_access_scope_status_and_list_shape(store, params, expected):
    client, ids = store
    response = await client.get("/api/risk-acceptances", params=params)

    assert response.status_code == 200
    data = response.json()
    assert isinstance(data, list)
    assert {row["id"] for row in data} == {ids[name] for name in expected}
    for row in data:
        assert row["comment_count"] == (1 if row["id"] == ids["matching"] else 0)
        assert row["created_by_name"] in ("test-user-1", "other")


@pytest.fixture
async def resubmit_store(app, team_member_client, team_member_user, monkeypatch):
    monkeypatch.setattr(RiskAcceptance.__table__.c.scope, "type", JSON())
    active_index = next(
        index for index in RiskAcceptance.__table__.indexes if index.name == "uq_risk_acceptances_active_scope"
    )
    monkeypatch.setitem(active_index.dialect_options["sqlite"], "where", text("status IN ('requested', 'approved')"))
    monkeypatch.setattr(risk_acceptances, "log_action", AsyncMock())
    monkeypatch.setattr(risk_acceptances.sub_svc, "broadcast_subscription_event", AsyncMock())
    monkeypatch.setattr(risk_acceptances, "_prepare_review_emails", AsyncMock(return_value=()))
    monkeypatch.setattr(
        risk_acceptances.sx,
        "get_affected_deployments",
        AsyncMock(
            return_value=[
                {
                    "namespace": "payments",
                    "cluster_name": "cluster-a",
                    "deployment_id": "dep-a",
                    "image_name": "image-a",
                },
            ]
        ),
    )
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            for model in (User, CveAlias, RiskAcceptance, RiskAcceptanceComment):
                await connection.run_sync(model.__table__.create)
        async with sessions() as session:
            session.add(
                User(
                    id=team_member_user.id,
                    username="requester",
                    email="requester@example.com",
                    role=UserRole.team_member,
                )
            )
            await session.commit()

        async def override_db():
            async with sessions() as session:
                yield session

        app.dependency_overrides[get_app_db] = override_db
        yield team_member_client, sessions
    finally:
        await engine.dispose()


async def test_separate_deployment_acceptances_on_one_cve(resubmit_store):
    client, _ = resubmit_store
    deployments = risk_acceptances.sx.get_affected_deployments.return_value
    deployments.append({**deployments[0], "deployment_id": "dep-b"})
    for deployment_id in ("dep-a", "dep-b"):
        payload = {
            "cve_id": "CVE-2024-0001",
            "justification": "Deployment has compensating controls",
            "scope": {
                "mode": "deployment",
                "targets": [{"cluster_name": "cluster-a", "namespace": "payments", "deployment_id": deployment_id}],
            },
        }
        response = await client.post("/api/risk-acceptances", json=payload)
        assert response.status_code == 201, response.text
        assert response.json()["scope"]["targets"][0]["deployment_id"] == deployment_id
    duplicate = await client.post("/api/risk-acceptances", json=payload)
    assert duplicate.status_code == 409


async def test_cannot_modify_another_creators_visible_acceptance(store):
    client, ids = store
    response = await client.put(
        f"/api/risk-acceptances/{ids['matching']}",
        json={"justification": "Different justification", "scope": {"mode": "all", "targets": []}},
    )
    assert response.status_code == 403


@pytest.mark.parametrize("conflict", [False, True])
@pytest.mark.parametrize(
    "scope",
    [
        {"mode": "all", "targets": []},
        {"mode": "namespace", "targets": [{"namespace": "payments", "cluster_name": "cluster-a"}]},
    ],
)
async def test_resubmit_rejected_unchanged_scope(resubmit_store, team_member_user, conflict, scope):
    client, sessions = resubmit_store
    async with sessions() as session:
        rejected = RiskAcceptance(
            cve_id="CVE-2024-0001",
            status=RiskStatus.rejected,
            justification="Original justification",
            scope=scope,
            scope_key=scope_key(RiskScope(**scope)),
            created_by=team_member_user.id,
        )
        session.add(rejected)
        await session.flush()
        rejected_id = rejected.id
        if conflict:
            active = RiskAcceptance(
                cve_id=rejected.cve_id,
                status=RiskStatus.requested,
                justification="Active justification",
                scope=scope,
                scope_key=rejected.scope_key,
                created_by=team_member_user.id,
            )
            session.add(active)
            await session.flush()
            active_id = active.id
        await session.commit()

    response = await client.put(
        f"/api/risk-acceptances/{rejected_id}", json={"justification": "Updated justification", "scope": scope}
    )

    assert response.status_code == (409 if conflict else 200)
    expected_status = (
        RiskStatus.rejected if conflict else (RiskStatus.requested if scope["mode"] == "all" else RiskStatus.approved)
    )
    async with sessions() as session:
        stored = await session.get(RiskAcceptance, rejected_id)
        assert stored.status == expected_status
        assert stored.justification == ("Original justification" if conflict else "Updated justification")
        if conflict:
            active = await session.get(RiskAcceptance, active_id)
            assert active.status == RiskStatus.requested
            assert active.justification == "Active justification"
        else:
            assert response.json()["status"] == expected_status.value


@pytest.mark.parametrize(
    ("constraint", "sqlstate", "is_conflict"),
    [
        ("uq_risk_acceptances_active_scope", "23505", True),
        ("unrelated_unique", "23505", False),
        ("uq_risk_acceptances_active_scope", "23503", False),
    ],
)
async def test_resubmit_flush_conflict_does_not_mask_other_integrity_errors(
    team_member_client, mock_app_db, team_member_user, monkeypatch, constraint, sqlstate, is_conflict
):
    ra = RiskAcceptance(
        id=uuid4(),
        cve_id="CVE-2024-0001",
        status=RiskStatus.rejected,
        justification="Original justification",
        scope={"mode": "all", "targets": []},
        scope_key=scope_key(RiskScope(mode="all")),
        created_by=team_member_user.id,
    )
    found, empty = MagicMock(), MagicMock()
    found.scalar_one_or_none.return_value = ra
    empty.scalar_one_or_none.return_value = None
    mock_app_db.execute.side_effect = [found, empty]
    driver_error = Exception("database constraint failure")
    driver_error.constraint_name = constraint
    driver_error.sqlstate = sqlstate
    adapted_error = Exception("adapted database failure")
    adapted_error.__cause__ = driver_error
    failure = IntegrityError("UPDATE risk_acceptances", {}, adapted_error)
    mock_app_db.flush.side_effect = failure
    monkeypatch.setattr(
        risk_acceptances.sx,
        "get_affected_deployments",
        AsyncMock(
            return_value=[
                {
                    "namespace": "payments",
                    "cluster_name": "cluster-a",
                    "deployment_id": "dep-a",
                    "image_name": "image-a",
                }
            ]
        ),
    )
    broadcast = AsyncMock()
    monkeypatch.setattr(risk_acceptances.sub_svc, "broadcast_subscription_event", broadcast)
    payload = {"justification": "Updated justification", "scope": {"mode": "all", "targets": []}}

    if is_conflict:
        response = await team_member_client.put(f"/api/risk-acceptances/{ra.id}", json=payload)
        assert response.status_code == 409
    else:
        with pytest.raises(IntegrityError) as raised:
            await team_member_client.put(f"/api/risk-acceptances/{ra.id}", json=payload)
        assert raised.value is failure
    mock_app_db.rollback.assert_awaited_once()
    mock_app_db.commit.assert_not_awaited()
    broadcast.assert_not_awaited()
