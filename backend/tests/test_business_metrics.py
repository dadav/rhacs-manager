"""Business KPIs on the worker-only metrics port: queries, exposition, isolation."""

from collections.abc import AsyncGenerator
from datetime import date, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from prometheus_client import generate_latest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.metrics import BUSINESS_LAST_SUCCESS_METRIC, BusinessMetricsCollector
from app.models.audit_log import AuditLog
from app.models.cve_snapshot import CveSnapshot
from app.models.escalation import Escalation
from app.models.remediation import Remediation, RemediationStatus
from app.models.risk_acceptance import RiskAcceptance, RiskStatus
from app.models.user import User, UserRole
from app.models.user_namespace_snapshot import UserNamespaceSnapshot
from app.services import business_metrics as bm

NOW = datetime(2026, 12, 9, 12, 0, 0)
PAYMENTS = ("payments", "cluster-a")
ORDERS = ("orders", "cluster-b")


@pytest.fixture
async def store() -> AsyncGenerator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        for model in (User, UserNamespaceSnapshot, AuditLog, Remediation, Escalation, RiskAcceptance, CveSnapshot):
            await connection.run_sync(model.__table__.create)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


async def _add(factory, *rows) -> None:
    async with factory() as session:
        session.add_all(rows)
        await session.commit()


def _user(user_id: str, role=UserRole.team_member) -> User:
    return User(id=user_id, username=user_id, email=f"{user_id}@example.com", role=role)


def _snapshot(user_id: str, namespaces, *, seen: datetime, has_all: bool = False) -> UserNamespaceSnapshot:
    return UserNamespaceSnapshot(
        user_id=user_id,
        namespaces=[list(pair) for pair in namespaces],
        has_all_namespaces=has_all,
        namespaces_hash="x",
        last_seen_at=seen,
    )


def _remediation(cve_id: str, pair, status: RemediationStatus, **fields) -> Remediation:
    namespace, cluster = pair
    return Remediation(
        cve_id=cve_id, namespace=namespace, cluster_name=cluster, status=status, created_by="dev", **fields
    )


def _ra(status: RiskStatus, scope: dict, cve_id: str = "CVE-1") -> RiskAcceptance:
    return RiskAcceptance(
        cve_id=cve_id, status=status, justification="j", scope=scope, scope_key=cve_id + status.value, created_by="dev"
    )


async def test_users_active_splits_visited_and_acted_per_window(store) -> None:
    await _add(store, _user("dev"), _user("old"), _user("sec", UserRole.sec_team))
    await _add(
        store,
        _snapshot("dev", [PAYMENTS], seen=NOW - timedelta(hours=2)),
        _snapshot("old", [PAYMENTS], seen=NOW - timedelta(days=10)),
        _snapshot("sec", [], seen=NOW - timedelta(days=3), has_all=True),
        AuditLog(user_id="dev", action="remediation_created", entity_type="remediation", created_at=NOW),
        AuditLog(user_id="dev", action="remediation_updated", entity_type="remediation", created_at=NOW),
        AuditLog(user_id=None, action="remediation_auto_resolved", entity_type="remediation", created_at=NOW),
    )
    async with store() as session:
        active = await bm.users_active(session, NOW)
        total = await bm.users_total(session)

    assert total == {("team_member",): 2.0, ("sec_team",): 1.0}
    assert active[("1d", "team_member", "visited")] == 1.0
    assert active[("7d", "team_member", "visited")] == 1.0
    assert active[("30d", "team_member", "visited")] == 2.0
    assert active[("7d", "sec_team", "visited")] == 1.0
    assert ("1d", "sec_team", "visited") not in active
    # Two audit entries by one user count once; system entries have no actor.
    assert active[("1d", "team_member", "acted")] == 1.0
    assert not any(labels[1] == "system" for labels in active)


async def test_namespace_active_users_excludes_sec_team_and_wildcard(store) -> None:
    await _add(store, _user("dev"), _user("dev2"), _user("star"), _user("sec", UserRole.sec_team))
    await _add(
        store,
        _snapshot("dev", [PAYMENTS, ORDERS], seen=NOW - timedelta(hours=1)),
        _snapshot("dev2", [PAYMENTS], seen=NOW - timedelta(days=5)),
        _snapshot("star", [PAYMENTS], seen=NOW, has_all=True),
        _snapshot("sec", [PAYMENTS], seen=NOW),
    )
    async with store() as session:
        samples = await bm.namespace_active_users(session, NOW)

    assert samples == {
        ("cluster-a", "payments", "1d"): 1.0,
        ("cluster-a", "payments", "7d"): 2.0,
        ("cluster-a", "payments", "30d"): 2.0,
        ("cluster-b", "orders", "1d"): 1.0,
        ("cluster-b", "orders", "7d"): 1.0,
        ("cluster-b", "orders", "30d"): 1.0,
    }


async def test_audit_actions_by_actor_role(store) -> None:
    await _add(store, _user("dev"), _user("sec", UserRole.sec_team))
    await _add(
        store,
        AuditLog(user_id="dev", action="remediation_created", entity_type="remediation"),
        AuditLog(user_id="dev", action="remediation_created", entity_type="remediation"),
        AuditLog(user_id="sec", action="remediation_created", entity_type="remediation"),
        AuditLog(user_id=None, action="remediation_auto_resolved", entity_type="remediation"),
    )
    async with store() as session:
        samples = await bm.audit_actions(session)

    assert samples == {
        ("remediation_created", "team_member"): 2.0,
        ("remediation_created", "sec_team"): 1.0,
        ("remediation_auto_resolved", "system"): 1.0,
    }


async def test_workflow_state_gauges_per_location(store) -> None:
    await _add(store, _user("dev"))
    await _add(
        store,
        _remediation("CVE-1", PAYMENTS, RemediationStatus.open, target_date=date(2026, 12, 1)),
        _remediation("CVE-2", PAYMENTS, RemediationStatus.in_progress, target_date=date(2026, 12, 31)),
        _remediation("CVE-3", ORDERS, RemediationStatus.resolved, target_date=date(2026, 11, 1)),
        Escalation(cve_id="CVE-1", namespace="payments", cluster_name="cluster-a", level=1),
        Escalation(cve_id="CVE-2", namespace="payments", cluster_name="cluster-a", level=2),
    )
    async with store() as session:
        remediations = await bm.remediations(session)
        overdue = await bm.remediations_overdue(session, NOW.date())
        escalations = await bm.escalations(session)

    assert remediations == {
        ("cluster-a", "payments", "open"): 1.0,
        ("cluster-a", "payments", "in_progress"): 1.0,
        ("cluster-b", "orders", "resolved"): 1.0,
    }
    # Resolved items are never overdue, future target dates are not either.
    assert overdue == {("cluster-a", "payments"): 1.0}
    assert escalations == {("cluster-a", "payments", "1"): 1.0, ("cluster-a", "payments", "2"): 1.0}


async def test_risk_acceptances_count_once_per_target_pair(store) -> None:
    await _add(store, _user("dev"))
    two_pairs = {
        "mode": "namespace",
        "targets": [
            {"cluster_name": "cluster-a", "namespace": "payments"},
            {"cluster_name": "cluster-b", "namespace": "orders"},
        ],
    }
    await _add(
        store,
        _ra(RiskStatus.requested, two_pairs, "CVE-1"),
        _ra(RiskStatus.approved, {"mode": "all", "targets": []}, "CVE-2"),
    )
    async with store() as session:
        samples = await bm.risk_acceptances(session)

    assert samples == {
        ("cluster-a", "payments", "requested"): 1.0,
        ("cluster-b", "orders", "requested"): 1.0,
        ("*", "*", "approved"): 1.0,
    }


async def test_open_cves_reads_only_the_newest_snapshot(store) -> None:
    await _add(
        store,
        CveSnapshot(
            snapshot_date=date(2026, 12, 8), cluster_name="*", namespace="*", severity=4, count_total=9, count_visible=9
        ),
        CveSnapshot(
            snapshot_date=date(2026, 12, 9), cluster_name="*", namespace="*", severity=4, count_total=5, count_visible=3
        ),
        CveSnapshot(
            snapshot_date=date(2026, 12, 9),
            cluster_name="cluster-a",
            namespace="payments",
            severity=2,
            count_total=2,
            count_visible=0,
        ),
    )
    async with store() as session:
        samples, latest = await bm.open_cves(session)

    assert latest == date(2026, 12, 9)
    assert samples == {
        ("*", "*", "critical", "total"): 5.0,
        ("*", "*", "critical", "visible"): 3.0,
        ("cluster-a", "payments", "moderate", "total"): 2.0,
        ("cluster-a", "payments", "moderate", "visible"): 0.0,
    }


async def test_open_cves_empty_before_first_snapshot(store) -> None:
    async with store() as session:
        assert await bm.open_cves(session) == ({}, None)


def test_remediation_durations_split_span_and_resolution() -> None:
    resolved = [
        bm.ResolvedRemediation("CVE-1", "cluster-a", "payments", NOW - timedelta(days=2), NOW, auto_resolved=False),
        bm.ResolvedRemediation("CVE-2", "cluster-a", "payments", NOW - timedelta(days=1), NOW, auto_resolved=True),
        # Unknown first_seen: only the workflow span counts.
        bm.ResolvedRemediation("CVE-3", "cluster-a", "payments", NOW - timedelta(days=1), NOW, auto_resolved=False),
    ]
    first_seen = {"CVE-1": NOW - timedelta(days=10), "CVE-2": NOW - timedelta(days=4), "CVE-3": None}

    sums, counts = bm.remediation_durations(resolved, first_seen)

    day = 86400.0
    assert sums[("cluster-a", "payments", "workflow", "manual")] == 3 * day
    assert counts[("cluster-a", "payments", "workflow", "manual")] == 2
    assert sums[("cluster-a", "payments", "exposure", "manual")] == 10 * day
    assert counts[("cluster-a", "payments", "exposure", "manual")] == 1
    assert sums[("cluster-a", "payments", "exposure", "auto")] == 4 * day
    assert counts[("cluster-a", "payments", "workflow", "auto")] == 1


async def test_resolved_remediations_mark_auto_resolution(store) -> None:
    await _add(store, _user("dev"))
    await _add(
        store,
        _remediation("CVE-1", PAYMENTS, RemediationStatus.resolved, resolved_at=NOW, resolved_by="dev"),
        _remediation("CVE-2", PAYMENTS, RemediationStatus.resolved, resolved_at=NOW),
        _remediation("CVE-3", PAYMENTS, RemediationStatus.in_progress),
    )
    async with store() as session:
        resolved = await bm.resolved_remediations(session)

    assert {(item.cve_id, item.auto_resolved) for item in resolved} == {("CVE-1", False), ("CVE-2", True)}


def _registry_text(collector: BusinessMetricsCollector) -> str:
    from prometheus_client import CollectorRegistry

    registry = CollectorRegistry()
    registry.register(collector)
    return generate_latest(registry).decode()


def test_collector_replaces_vanished_series_on_publish() -> None:
    collector = BusinessMetricsCollector()
    body = _registry_text(collector)
    assert f"\n{BUSINESS_LAST_SUCCESS_METRIC} " not in body
    assert "# TYPE rhacs_manager_remediations gauge" in body

    collector.publish({"rhacs_manager_remediations": {("cluster-a", "payments", "open"): 2.0}}, 1000.0)
    body = _registry_text(collector)
    assert 'rhacs_manager_remediations{cluster="cluster-a",namespace="payments",status="open"} 2.0' in body
    assert f"{BUSINESS_LAST_SUCCESS_METRIC} 1000.0" in body

    collector.publish({"rhacs_manager_remediations": {("cluster-b", "orders", "open"): 1.0}}, 2000.0)
    body = _registry_text(collector)
    assert 'namespace="payments"' not in body
    assert 'rhacs_manager_remediations{cluster="cluster-b",namespace="orders",status="open"} 1.0' in body


def test_every_spec_has_a_unique_name_and_is_collected() -> None:
    assert len(bm.METRIC_NAMES) == len(bm.METRIC_SPECS)
    body = _registry_text(BusinessMetricsCollector())
    for spec in bm.METRIC_SPECS:
        assert f"# TYPE {spec.name} gauge" in body


def test_business_metrics_never_reach_the_default_registry() -> None:
    # The default registry backs the unauthenticated /metrics on the API port.
    import app.metrics
    import app.tasks.scheduler  # noqa: F401

    app.metrics.BUSINESS_COLLECTOR.publish(
        {"rhacs_manager_remediations": {("cluster-a", "payments", "open"): 1.0}}, 1.0
    )
    body = generate_latest().decode()
    for spec in bm.METRIC_SPECS:
        assert spec.name not in body
    assert BUSINESS_LAST_SUCCESS_METRIC not in body
    app.metrics.BUSINESS_COLLECTOR.publish({}, 0.0)


async def test_run_business_metrics_publishes_and_keeps_snapshot_on_failure(store) -> None:
    from app.tasks import scheduler

    await _add(store, _user("dev"))
    await _add(
        store,
        _remediation(
            "CVE-1", PAYMENTS, RemediationStatus.resolved, resolved_at=NOW, created_at=NOW - timedelta(days=1)
        ),
    )
    collector = BusinessMetricsCollector()
    sx_info = AsyncMock(return_value={"CVE-1": (4, NOW - timedelta(days=3))})
    with (
        patch.object(scheduler, "AppSessionLocal", store),
        patch.object(scheduler, "StackRoxSessionLocal", store),
        patch.object(scheduler, "BUSINESS_COLLECTOR", collector),
        patch("app.stackrox.queries.get_cve_severity_and_first_seen", sx_info),
    ):
        await scheduler.run_business_metrics()
        first = _registry_text(collector)

        with (
            patch.object(scheduler.business_metrics, "collect_app_metrics", AsyncMock(side_effect=RuntimeError)),
            pytest.raises(RuntimeError),
        ):
            await scheduler.run_business_metrics()
        after_failure = _registry_text(collector)

    expected = (
        'rhacs_manager_remediation_duration_seconds_sum{cluster="cluster-a",namespace="payments",'
        'resolution="auto",span="exposure"} 259200.0'
    )
    assert expected in first
    assert 'rhacs_manager_users_total{role="team_member"} 1.0' in first
    assert after_failure == first
