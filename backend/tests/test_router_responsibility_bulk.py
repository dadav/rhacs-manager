"""Route tests for repository suggestions, preview and bulk assignment of responsibility rules (ADR 0013)."""

from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import JSON, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth.middleware import CurrentUser
from app.deps import get_app_db, get_current_user
from app.models.audit_log import AuditLog
from app.models.remediation import Remediation, RemediationStatus
from app.models.responsibility_rule import ResponsibilityRule
from app.models.user import User, UserRole
from app.services import responsibility_rule_service

URL = "/api/responsibility-rules"
REPO = "registry:5000/obs/grafana"
SEC_USER_ID = "sec-user-1"


def _entry(index: int, images: list[str], cluster: str = "east", namespace: str | None = None) -> dict:
    return {
        "deployment_id": f"dep-{index:03d}",
        "deployment_name": f"grafana-{index:03d}",
        "namespace": namespace or f"ns-{index:03d}",
        "cluster_name": cluster,
        "image_names": images,
    }


def _target(item: dict) -> dict:
    return {
        "cluster_name": item["cluster_name"],
        "namespace": item["namespace"],
        "deployment_id": item["deployment_id"],
        "rule_id": item["rule_id"],
        "rule_version": item["rule_version"],
    }


@pytest.fixture
async def store(app: FastAPI, sec_team_user: CurrentUser, monkeypatch, tmp_path):
    monkeypatch.setattr(AuditLog.__table__.c.details, "type", JSON())
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'bulk.db'}")
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        for model in (User, ResponsibilityRule, Remediation, AuditLog):
            await connection.run_sync(model.__table__.create)
    async with session_factory() as session:
        now = datetime.now(UTC).replace(tzinfo=None)
        session.add(
            User(id=SEC_USER_ID, username="secadmin", email="sec@example.com", role=UserRole.sec_team, created_at=now)
        )
        await session.commit()

    async def override_app_db() -> AsyncGenerator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_app_db] = override_app_db
    app.dependency_overrides[get_current_user] = lambda: sec_team_user
    inventory: dict[str, dict] = {}

    async def candidates(_session, repository: str) -> list[dict]:
        return [
            entry for entry in inventory.values() if any(name.startswith(repository) for name in entry["image_names"])
        ]

    async def by_ids(_session, deployment_ids: list[str]) -> dict[str, dict]:
        return {dep_id: inventory[dep_id] for dep_id in deployment_ids if dep_id in inventory}

    with (
        patch.object(responsibility_rule_service.sx, "get_repository_inventory_candidates", side_effect=candidates),
        patch.object(responsibility_rule_service.sx, "get_deployment_inventory", side_effect=by_ids),
    ):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield {"client": client, "session_factory": session_factory, "inventory": inventory}
    await engine.dispose()


async def _seed_rule(session_factory, entry: dict, repositories: list[str], version: int = 1) -> ResponsibilityRule:
    async with session_factory() as session:
        now = datetime.now(UTC).replace(tzinfo=None)
        rule = ResponsibilityRule(
            id=uuid4(),
            cluster_name=entry["cluster_name"],
            namespace=entry["namespace"],
            deployment_id=entry["deployment_id"],
            deployment_name=entry["deployment_name"],
            repositories=repositories,
            version=version,
            created_by=SEC_USER_ID,
            created_at=now,
            updated_at=now,
        )
        session.add(rule)
        await session.commit()
        return rule


async def _rules(session_factory) -> dict[str, ResponsibilityRule]:
    async with session_factory() as session:
        rules = (await session.execute(select(ResponsibilityRule))).scalars().all()
        return {rule.deployment_id: rule for rule in rules}


async def _audit(session_factory) -> list[AuditLog]:
    async with session_factory() as session:
        return list((await session.execute(select(AuditLog))).scalars().all())


async def _preview(client: httpx.AsyncClient, repository: str = REPO) -> list[dict]:
    response = await client.get(URL + "/preview", params={"repository": repository})
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def test_preview_returns_all_exact_matches_sorted_with_status(store):
    inventory = store["inventory"]
    for index in range(300):
        variant = [f"{REPO}:10.{index}", f"{REPO}@sha256:{index:064d}", f"{REPO}:latest"][index % 3]
        inventory[f"dep-{index:03d}"] = _entry(
            index, [variant, "registry:5000/obs/sidecar:1"], cluster="west" if index % 2 else "east"
        )
    inventory["dep-900"] = _entry(900, ["registry:5000/obs/grafana-agent:1"])
    inventory["dep-901"] = _entry(901, ["registry/obs/grafana:1", "other:5000/obs/grafana:1"])
    await _seed_rule(store["session_factory"], inventory["dep-001"], ["registry:5000/obs/sidecar"])
    await _seed_rule(store["session_factory"], inventory["dep-002"], [REPO], version=3)

    items = await _preview(store["client"])

    assert len(items) == 300
    keys = [(i["cluster_name"], i["namespace"], i["deployment_name"], i["deployment_id"]) for i in items]
    assert keys == sorted(keys)
    by_id = {item["deployment_id"]: item for item in items}
    assert "dep-900" not in by_id and "dep-901" not in by_id
    assert by_id["dep-000"]["status"] == "new" and by_id["dep-000"]["rule_id"] is None
    assert by_id["dep-000"]["repositories"] == [REPO, "registry:5000/obs/sidecar"]
    assert by_id["dep-001"]["status"] == "extend" and by_id["dep-001"]["rule_version"] == 1
    assert by_id["dep-002"]["status"] == "assigned" and by_id["dep-002"]["rule_version"] == 3


async def test_preview_rejects_non_exact_repository(store):
    for value in (f"{REPO}:1", f"{REPO}@sha256:abc", "grafana"):
        response = await store["client"].get(URL + "/preview", params={"repository": value})
        assert response.status_code == 400
        assert response.json()["detail"] == "Bitte ein exaktes Image-Repository ohne Tag oder Digest angeben"


async def test_repository_suggestions_are_distinct_and_exclude_tag_only_matches(store):
    images = {
        f"{REPO}:10.1": {"dep-1", "dep-2"},
        f"{REPO}@sha256:abc": {"dep-2", "dep-3"},
        "registry:5000/obs/grafana-agent:1": {"dep-4"},
        "registry:5000/obs/loki:grafana": {"dep-5"},
    }
    with patch.object(responsibility_rule_service.sx, "get_image_name_deployments", AsyncMock(return_value=images)):
        response = await store["client"].get(URL + "/repositories", params={"q": "GRAFANA"})
    assert response.status_code == 200
    assert response.json() == [
        {"repository": REPO, "deployment_count": 3},
        {"repository": "registry:5000/obs/grafana-agent", "deployment_count": 1},
    ]
    assert (await store["client"].get(URL + "/repositories", params={"q": "g"})).status_code == 422


async def test_bulk_creates_and_extends_without_touching_assigned_rules_or_history(store, caplog):
    caplog.set_level("INFO", logger=responsibility_rule_service.__name__)
    inventory, session_factory = store["inventory"], store["session_factory"]
    for index in range(3):
        inventory[f"dep-{index:03d}"] = _entry(index, [f"{REPO}:1", "registry:5000/obs/sidecar:1"])
    extended = await _seed_rule(session_factory, inventory["dep-001"], ["registry:5000/obs/sidecar"])
    assigned = await _seed_rule(session_factory, inventory["dep-002"], [REPO], version=4)
    async with session_factory() as session:
        now = datetime.now(UTC).replace(tzinfo=None)
        session.add(
            Remediation(
                id=uuid4(),
                cve_id="CVE-2024-0001",
                namespace="ns-001",
                cluster_name="east",
                responsibility_key=f"rule:{extended.id}",
                status=RemediationStatus.resolved,
                created_by=SEC_USER_ID,
                created_at=now,
                updated_at=now,
            )
        )
        await session.commit()
    items = await _preview(store["client"])

    response = await store["client"].post(
        URL + "/bulk", json={"repository": REPO, "targets": [_target(i) for i in items]}
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"created": 1, "extended": 1, "unchanged": 1}
    rules = await _rules(session_factory)
    assert rules["dep-000"].repositories == [REPO] and rules["dep-000"].version == 1
    assert rules["dep-001"].id == extended.id and rules["dep-001"].version == 2
    assert rules["dep-001"].repositories == ["registry:5000/obs/grafana", "registry:5000/obs/sidecar"]
    assert rules["dep-002"].version == 4 and rules["dep-002"].updated_at == assigned.updated_at
    audit = await _audit(session_factory)
    assert sorted(entry.action for entry in audit) == ["responsibility_rule_created", "responsibility_rule_updated"]
    assert all(entry.details["bulk_repository"] == REPO for entry in audit)
    async with session_factory() as session:
        (remediation,) = (await session.execute(select(Remediation))).scalars().all()
    assert remediation.responsibility_key == f"rule:{extended.id}"
    assert remediation.status == RemediationStatus.resolved


async def test_bulk_only_assigns_confirmed_targets(store):
    inventory = store["inventory"]
    for index in range(3):
        inventory[f"dep-{index:03d}"] = _entry(index, [f"{REPO}:1"])
    items = await _preview(store["client"])

    response = await store["client"].post(URL + "/bulk", json={"repository": REPO, "targets": [_target(items[0])]})

    assert response.json() == {"created": 1, "extended": 0, "unchanged": 0}
    assert set(await _rules(store["session_factory"])) == {"dep-000"}


@pytest.mark.parametrize(
    "change",
    [
        "rule_version_bumped",
        "rule_recreated",
        "rule_created_meanwhile",
        "deployment_moved",
        "repository_removed",
        "deployment_gone",
    ],
)
async def test_bulk_conflict_rejects_whole_change(store, change):
    inventory, session_factory = store["inventory"], store["session_factory"]
    for index in range(3):
        inventory[f"dep-{index:03d}"] = _entry(index, [f"{REPO}:1"])
    rule = await _seed_rule(session_factory, inventory["dep-001"], ["registry:5000/obs/other"])
    items = await _preview(store["client"])

    async with session_factory() as session:
        stored = await session.get(ResponsibilityRule, rule.id)
        if change == "rule_version_bumped":
            stored.version = 2
        elif change == "rule_recreated":
            await session.delete(stored)
            await session.flush()
            session.add(
                ResponsibilityRule(
                    id=uuid4(),
                    cluster_name="east",
                    namespace="ns-001",
                    deployment_id="dep-001",
                    deployment_name="grafana-001",
                    repositories=["registry:5000/obs/other"],
                    version=1,
                    created_by=SEC_USER_ID,
                )
            )
        await session.commit()
    if change == "rule_created_meanwhile":
        await _seed_rule(session_factory, inventory["dep-000"], ["registry:5000/obs/other"])
    elif change == "deployment_moved":
        inventory["dep-002"] = {**inventory["dep-002"], "namespace": "elsewhere"}
    elif change == "repository_removed":
        inventory["dep-002"] = {**inventory["dep-002"], "image_names": [f"{REPO}-agent:1"]}
    elif change == "deployment_gone":
        del inventory["dep-002"]
    before = {dep_id: (r.version, list(r.repositories)) for dep_id, r in (await _rules(session_factory)).items()}

    response = await store["client"].post(
        URL + "/bulk", json={"repository": REPO, "targets": [_target(i) for i in items]}
    )

    assert response.status_code == 409
    after = {dep_id: (r.version, list(r.repositories)) for dep_id, r in (await _rules(session_factory)).items()}
    assert after == before
    assert await _audit(session_factory) == []


async def test_bulk_rolls_back_rules_and_audit_when_a_write_fails(store):
    inventory, session_factory = store["inventory"], store["session_factory"]
    for index in range(3):
        inventory[f"dep-{index:03d}"] = _entry(index, [f"{REPO}:1"])
    items = await _preview(store["client"])
    real_log = responsibility_rule_service.log_action
    calls = 0

    async def failing_log(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OperationalError("insert", {}, Exception("disk full"))
        return await real_log(*args, **kwargs)

    with (
        patch.object(responsibility_rule_service, "log_action", side_effect=failing_log),
        pytest.raises(OperationalError),
    ):
        await store["client"].post(URL + "/bulk", json={"repository": REPO, "targets": [_target(i) for i in items]})

    assert await _rules(session_factory) == {}
    assert await _audit(session_factory) == []


async def test_bulk_validates_request(store):
    store["inventory"]["dep-000"] = _entry(0, [f"{REPO}:1"])
    (item,) = await _preview(store["client"])
    client = store["client"]
    assert (await client.post(URL + "/bulk", json={"repository": REPO, "targets": []})).status_code == 422
    duplicate = await client.post(URL + "/bulk", json={"repository": REPO, "targets": [_target(item), _target(item)]})
    assert duplicate.status_code == 400
    assert (
        await client.post(URL + "/bulk", json={"repository": f"{REPO}:1", "targets": [_target(item)]})
    ).status_code == 400
    half = {**_target(item), "rule_id": str(uuid4())}
    assert (await client.post(URL + "/bulk", json={"repository": REPO, "targets": [half]})).status_code == 422
    assert await _rules(store["session_factory"]) == {}


async def test_inventory_or_rule_read_failure_is_503_not_empty(store):
    client = store["client"]
    failure = AsyncMock(side_effect=OperationalError("select", {}, Exception("down")))
    with patch.object(responsibility_rule_service.sx, "get_repository_inventory_candidates", failure):
        assert (await client.get(URL + "/preview", params={"repository": REPO})).status_code == 503
    with patch.object(responsibility_rule_service.sx, "get_image_name_deployments", failure):
        assert (await client.get(URL + "/repositories", params={"q": "grafana"})).status_code == 503
    store["inventory"]["dep-000"] = _entry(0, [f"{REPO}:1"])
    (item,) = await _preview(client)
    with patch.object(responsibility_rule_service.sx, "get_deployment_inventory", failure):
        response = await client.post(URL + "/bulk", json={"repository": REPO, "targets": [_target(item)]})
    assert response.status_code == 503
    with patch.object(responsibility_rule_service, "_rules_by_identity", failure):
        assert (await client.get(URL + "/preview", params={"repository": REPO})).status_code == 503
    assert await _rules(store["session_factory"]) == {}


async def test_non_sec_team_users_are_rejected(store, app, team_member_user):
    team_member_user.has_all_namespaces = True
    app.dependency_overrides[get_current_user] = lambda: team_member_user
    client = store["client"]
    store["inventory"]["dep-000"] = _entry(0, [f"{REPO}:1"])
    target = {"cluster_name": "east", "namespace": "ns-000", "deployment_id": "dep-000"}
    assert (await client.get(URL + "/repositories", params={"q": "grafana"})).status_code == 403
    assert (await client.get(URL + "/preview", params={"repository": REPO})).status_code == 403
    assert (await client.post(URL + "/bulk", json={"repository": REPO, "targets": [target]})).status_code == 403
    assert await _rules(store["session_factory"]) == {}
