from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.deps import get_app_db
from app.models.cve_alias import CveAlias
from app.models.cve_priority import CvePriority, PriorityLevel
from app.models.user import User, UserRole
from app.routers import priorities


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"deadline": None}, None),
        ({"reason": "Updated reason"}, datetime(2027, 1, 1)),
        ({"deadline": "2027-03-01T00:00:00"}, datetime(2027, 3, 1)),
    ],
)
async def test_patch_deadline_response_and_persisted_value(
    app, sec_team_client, sec_team_user, monkeypatch, payload, expected
):
    monkeypatch.setattr(priorities, "log_action", AsyncMock())
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            for model in (User, CveAlias, CvePriority):
                await connection.run_sync(model.__table__.create)
        async with sessions() as session:
            session.add(User(id=sec_team_user.id, username="security", email="sec@example.com", role=UserRole.sec_team))
            await session.flush()
            priority = CvePriority(
                cve_id="CVE-2024-0001",
                priority=PriorityLevel.high,
                reason="Original reason",
                set_by=sec_team_user.id,
                deadline=datetime(2027, 1, 1),
            )
            session.add(priority)
            await session.commit()
            priority_id = priority.id

        async def override_db():
            async with sessions() as session:
                yield session

        app.dependency_overrides[get_app_db] = override_db
        response = await sec_team_client.patch(f"/api/priorities/{priority_id}", json=payload)

        assert response.status_code == 200
        assert response.json()["deadline"] == (expected.isoformat() if expected else None)
        async with sessions() as session:
            stored = await session.get(CvePriority, priority_id)
            assert stored.deadline == expected
    finally:
        await engine.dispose()
