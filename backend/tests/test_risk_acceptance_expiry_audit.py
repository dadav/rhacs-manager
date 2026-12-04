"""The scheduler's risk acceptance expiry job writes a user-less audit entry.

The app DB session is stubbed; the acceptance has a resolvable scope so the
subscription broadcast never opens a StackRox session.
"""

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

import app.tasks.scheduler as scheduler
from app.models.audit_log import AuditLog
from app.models.risk_acceptance import RiskAcceptance, RiskStatus


def _make_acceptance() -> RiskAcceptance:
    ra = RiskAcceptance()
    ra.id = uuid4()
    ra.cve_id = "CVE-2024-0001"
    ra.status = RiskStatus.approved
    ra.scope = {
        "mode": "namespace",
        "targets": [{"cluster_name": "cluster-a", "namespace": "payments"}],
    }
    return ra


def _session_factory_returning(acceptances: list[RiskAcceptance]):
    session = AsyncMock()
    session.add = MagicMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = acceptances
    session.execute.return_value = result

    @asynccontextmanager
    async def factory():
        yield session

    return factory, session


@pytest.mark.asyncio
async def test_expiry_writes_audit_entry_without_user(monkeypatch):
    acceptance = _make_acceptance()
    factory, session = _session_factory_returning([acceptance])
    monkeypatch.setattr(scheduler, "AppSessionLocal", factory)
    monkeypatch.setattr(scheduler.sub_svc, "broadcast_subscription_event", AsyncMock(return_value=0))

    await scheduler.run_expiry_check()

    assert acceptance.status == RiskStatus.expired
    session.add.assert_called_once()
    audit = session.add.call_args.args[0]
    assert isinstance(audit, AuditLog)
    assert audit.action == "risk_acceptance_expired"
    assert audit.user_id is None
    assert audit.entity_type == "risk_acceptance"
    assert audit.entity_id == str(acceptance.id)
    assert audit.details == {"old_status": "approved", "new_status": "expired"}
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_no_expired_acceptances_writes_no_audit(monkeypatch):
    factory, session = _session_factory_returning([])
    monkeypatch.setattr(scheduler, "AppSessionLocal", factory)

    await scheduler.run_expiry_check()

    session.add.assert_not_called()
