"""Business KPIs for the Prometheus business-metrics endpoint (pilot success measurement).

Every KPI is a pure read of the app DB (plus one StackRox read for MTTR exposure)
that returns label values and a number. ``app.metrics`` turns the result into
gauges on the worker-only, network-restricted business metrics port (ADR 0012).

Invariants:
- Labels never contain user ids or usernames.
- Only label combinations that occur are emitted (no zero series per namespace).
- Per-namespace activity counts only regular team members: sec-team and wildcard
  users see every namespace and would mark all of them as active.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.audit_log import AuditLog
from ..models.cve_snapshot import CveSnapshot
from ..models.remediation import Remediation, RemediationStatus, overdue_remediation_filters
from ..models.risk_acceptance import RiskAcceptance
from ..models.user import User, UserRole
from ..models.user_namespace_snapshot import UserNamespaceSnapshot
from .cve_subscription_service import risk_acceptance_scope_pairs
from .escalation_workspace import current_escalations
from .mttr_service import exposure_seconds

ACTIVITY_WINDOWS: dict[str, int] = {"1d": 1, "7d": 7, "30d": 30}
ALL_SCOPE = "*"
SYSTEM_ROLE = "system"
SEVERITY_NAMES = {0: "unknown", 1: "low", 2: "moderate", 3: "important", 4: "critical"}
RESOLVED_STATUSES = (RemediationStatus.resolved, RemediationStatus.verified)

# Location labels name the affected app location, not the scrape target. Plain
# `cluster`/`namespace` collide with labels Prometheus, the Prometheus Operator or
# federation attach to every series (the operator would rename ours to
# `exported_namespace`), so business labels must never use those names.
LOCATION_CLUSTER = "affected_cluster"
LOCATION_NAMESPACE = "affected_namespace"
RESERVED_LABEL_NAMES = frozenset(
    {
        "cluster",
        "container",
        "endpoint",
        "instance",
        "job",
        "namespace",
        "pod",
        "prometheus",
        "prometheus_replica",
        "service",
    }
)

LabelValues = tuple[str, ...]
Samples = dict[LabelValues, float]


@dataclass(frozen=True)
class MetricSpec:
    name: str
    documentation: str
    labelnames: tuple[str, ...]

    def __post_init__(self) -> None:
        reserved = [label for label in self.labelnames if label in RESERVED_LABEL_NAMES or label.startswith("__")]
        if reserved:
            raise ValueError(f"{self.name}: label names {reserved} collide with scrape/infrastructure labels")


METRIC_SPECS: tuple[MetricSpec, ...] = (
    MetricSpec(
        "rhacs_manager_users_total",
        "Known users by role.",
        ("role",),
    ),
    MetricSpec(
        "rhacs_manager_users_active",
        "Users active in the trailing window. kind=visited: signed in; kind=acted: wrote at least one audit entry.",
        ("window", "role", "kind"),
    ),
    MetricSpec(
        "rhacs_manager_namespace_active_users",
        "Team members (no sec team, no wildcard users) who signed in within the window with access to the namespace.",
        (LOCATION_CLUSTER, LOCATION_NAMESPACE, "window"),
    ),
    MetricSpec(
        "rhacs_manager_audit_actions",
        "Cumulative audit log entries by action and actor role (role=system for entries without a user).",
        ("action", "role"),
    ),
    MetricSpec(
        "rhacs_manager_remediations",
        "Remediations by location and status.",
        (LOCATION_CLUSTER, LOCATION_NAMESPACE, "status"),
    ),
    MetricSpec(
        "rhacs_manager_remediations_overdue",
        "Open or in-progress remediations whose target date has passed.",
        (LOCATION_CLUSTER, LOCATION_NAMESPACE),
    ),
    MetricSpec(
        "rhacs_manager_escalations",
        "Active escalation cases (cve, cluster, namespace) by location and current (highest) level.",
        (LOCATION_CLUSTER, LOCATION_NAMESPACE, "level"),
    ),
    MetricSpec(
        "rhacs_manager_risk_acceptances",
        "Risk acceptances by target location and status. One acceptance counts once per target pair; "
        "mode=all uses affected_cluster=affected_namespace='*'.",
        (LOCATION_CLUSTER, LOCATION_NAMESPACE, "status"),
    ),
    MetricSpec(
        "rhacs_manager_open_cves",
        "CVE counts from the newest daily cve_snapshots row. kind=total ignores thresholds, kind=visible applies them. "
        "affected_cluster=affected_namespace='*' is the org-wide deduplicated count.",
        (LOCATION_CLUSTER, LOCATION_NAMESPACE, "severity", "kind"),
    ),
    MetricSpec(
        "rhacs_manager_cve_snapshot_date_timestamp_seconds",
        "Unix timestamp (UTC midnight) of the cve_snapshots date behind rhacs_manager_open_cves.",
        (),
    ),
    MetricSpec(
        "rhacs_manager_remediation_duration_seconds_sum",
        "Sum of remediation durations. span=exposure: first StackRox sighting to resolution; "
        "span=workflow: remediation created to resolution. resolution=auto: resolved by the scheduler.",
        (LOCATION_CLUSTER, LOCATION_NAMESPACE, "span", "resolution"),
    ),
    MetricSpec(
        "rhacs_manager_remediation_duration_seconds_count",
        "Number of resolved remediations behind rhacs_manager_remediation_duration_seconds_sum.",
        (LOCATION_CLUSTER, LOCATION_NAMESPACE, "span", "resolution"),
    ),
)

METRIC_NAMES = frozenset(spec.name for spec in METRIC_SPECS)

BusinessMetrics = dict[str, Samples]


@dataclass(frozen=True)
class ResolvedRemediation:
    cve_id: str
    cluster_name: str
    namespace: str
    created_at: datetime
    resolved_at: datetime
    auto_resolved: bool


def _count_by(rows: Iterable[Iterable]) -> Samples:
    """Rows of (*label_values, count) into Samples with string label values."""
    samples: Samples = {}
    for row in rows:
        *labels, count = row
        samples[tuple(str(label) for label in labels)] = float(count)
    return samples


def _role(role: UserRole | str | None) -> str:
    if role is None:
        return SYSTEM_ROLE
    return role.value if isinstance(role, UserRole) else str(role)


async def users_total(session: AsyncSession) -> Samples:
    rows = (await session.execute(select(User.role, func.count()).group_by(User.role))).all()
    return _count_by((_role(role), count) for role, count in rows)


async def users_active(session: AsyncSession, now: datetime) -> Samples:
    samples: Samples = {}
    for window, days in ACTIVITY_WINDOWS.items():
        cutoff = now - timedelta(days=days)
        visited = await session.execute(
            select(User.role, func.count())
            .join(UserNamespaceSnapshot, UserNamespaceSnapshot.user_id == User.id)
            .where(UserNamespaceSnapshot.last_seen_at >= cutoff)
            .group_by(User.role)
        )
        for role, count in visited.all():
            samples[(window, _role(role), "visited")] = float(count)
        acted = await session.execute(
            select(User.role, func.count(func.distinct(AuditLog.user_id)))
            .join(User, User.id == AuditLog.user_id)
            .where(AuditLog.created_at >= cutoff)
            .group_by(User.role)
        )
        for role, count in acted.all():
            samples[(window, _role(role), "acted")] = float(count)
    return samples


async def namespace_active_users(session: AsyncSession, now: datetime) -> Samples:
    longest_cutoff = now - timedelta(days=max(ACTIVITY_WINDOWS.values()))
    rows = await session.execute(
        select(UserNamespaceSnapshot.namespaces, UserNamespaceSnapshot.last_seen_at)
        .join(User, User.id == UserNamespaceSnapshot.user_id)
        .where(
            UserNamespaceSnapshot.last_seen_at >= longest_cutoff,
            UserNamespaceSnapshot.has_all_namespaces.is_(False),
            User.role == UserRole.team_member,
        )
    )
    counts: Counter[LabelValues] = Counter()
    for namespaces, last_seen_at in rows.all():
        pairs = {(str(ns), str(cluster)) for ns, cluster in namespaces}
        for window, days in ACTIVITY_WINDOWS.items():
            if last_seen_at < now - timedelta(days=days):
                continue
            for namespace, cluster in pairs:
                counts[(cluster, namespace, window)] += 1
    return {labels: float(count) for labels, count in counts.items()}


async def audit_actions(session: AsyncSession) -> Samples:
    rows = await session.execute(
        select(AuditLog.action, User.role, func.count())
        .outerjoin(User, User.id == AuditLog.user_id)
        .group_by(AuditLog.action, User.role)
    )
    samples: Samples = defaultdict(float)
    for action, role, count in rows.all():
        samples[(action, _role(role))] += float(count)
    return dict(samples)


async def remediations(session: AsyncSession) -> Samples:
    rows = await session.execute(
        select(Remediation.cluster_name, Remediation.namespace, Remediation.status, func.count()).group_by(
            Remediation.cluster_name, Remediation.namespace, Remediation.status
        )
    )
    return _count_by((cluster, ns, status.value, count) for cluster, ns, status, count in rows.all())


async def remediations_overdue(session: AsyncSession, today: date) -> Samples:
    rows = await session.execute(
        select(Remediation.cluster_name, Remediation.namespace, func.count())
        .where(*overdue_remediation_filters(today))
        .group_by(Remediation.cluster_name, Remediation.namespace)
    )
    return _count_by(rows.all())


async def escalations(session: AsyncSession) -> Samples:
    """Active escalation cases at their current level, same case definition as the workspace queue."""
    current = current_escalations()
    rows = await session.execute(
        select(current.c.cluster_name, current.c.namespace, current.c.level, func.count()).group_by(
            current.c.cluster_name, current.c.namespace, current.c.level
        )
    )
    return _count_by(rows.all())


async def risk_acceptances(session: AsyncSession) -> Samples:
    rows = await session.execute(select(RiskAcceptance.status, RiskAcceptance.scope))
    counts: Counter[LabelValues] = Counter()
    for status, scope in rows.all():
        pairs = risk_acceptance_scope_pairs(scope) or [(ALL_SCOPE, ALL_SCOPE)]
        for namespace, cluster in pairs:
            counts[(cluster, namespace, status.value)] += 1
    return {labels: float(count) for labels, count in counts.items()}


async def open_cves(session: AsyncSession) -> tuple[Samples, date | None]:
    """Counts of the newest snapshot date, plus that date (None before the first snapshot)."""
    latest = (await session.execute(select(func.max(CveSnapshot.snapshot_date)))).scalar_one_or_none()
    if latest is None:
        return {}, None
    rows = await session.execute(
        select(
            CveSnapshot.cluster_name,
            CveSnapshot.namespace,
            CveSnapshot.severity,
            CveSnapshot.count_total,
            CveSnapshot.count_visible,
        ).where(CveSnapshot.snapshot_date == latest)
    )
    samples: Samples = {}
    for cluster, namespace, severity, count_total, count_visible in rows.all():
        severity_name = SEVERITY_NAMES.get(severity, "unknown")
        samples[(cluster, namespace, severity_name, "total")] = float(count_total)
        samples[(cluster, namespace, severity_name, "visible")] = float(count_visible)
    return samples, latest


async def resolved_remediations(session: AsyncSession) -> list[ResolvedRemediation]:
    rows = await session.execute(
        select(
            Remediation.cve_id,
            Remediation.cluster_name,
            Remediation.namespace,
            Remediation.created_at,
            Remediation.resolved_at,
            Remediation.resolved_by,
        ).where(Remediation.status.in_(RESOLVED_STATUSES), Remediation.resolved_at.is_not(None))
    )
    return [
        ResolvedRemediation(
            cve_id=row.cve_id,
            cluster_name=row.cluster_name,
            namespace=row.namespace,
            created_at=row.created_at,
            resolved_at=row.resolved_at,
            auto_resolved=row.resolved_by is None,
        )
        for row in rows.all()
    ]


def remediation_durations(
    resolved: list[ResolvedRemediation],
    first_seen_by_cve: dict[str, datetime | None],
) -> tuple[Samples, Samples]:
    """(sum, count) samples keyed by (cluster, namespace, span, resolution).

    Remediations with an unknown or negative span are left out of that span only.
    """
    sums: Samples = defaultdict(float)
    counts: Samples = defaultdict(float)
    for item in resolved:
        resolution = "auto" if item.auto_resolved else "manual"
        spans = {
            "workflow": _non_negative_seconds(item.resolved_at, item.created_at),
            "exposure": exposure_seconds(item.resolved_at, first_seen_by_cve.get(item.cve_id)),
        }
        for span, seconds in spans.items():
            if seconds is None:
                continue
            labels = (item.cluster_name, item.namespace, span, resolution)
            sums[labels] += seconds
            counts[labels] += 1
    return dict(sums), dict(counts)


def _non_negative_seconds(end: datetime, start: datetime) -> float | None:
    seconds = (end - start).total_seconds()
    return seconds if seconds >= 0 else None


def _date_timestamp(day: date) -> float:
    return (day - date(1970, 1, 1)).total_seconds()


async def collect_app_metrics(
    session: AsyncSession, now: datetime
) -> tuple[BusinessMetrics, list[ResolvedRemediation]]:
    """All app-DB KPIs, plus the resolved remediations whose exposure needs StackRox.

    ``now`` is naive UTC like the app's timestamp columns.
    """
    cve_samples, snapshot_date = await open_cves(session)
    metrics: BusinessMetrics = {
        "rhacs_manager_users_total": await users_total(session),
        "rhacs_manager_users_active": await users_active(session, now),
        "rhacs_manager_namespace_active_users": await namespace_active_users(session, now),
        "rhacs_manager_audit_actions": await audit_actions(session),
        "rhacs_manager_remediations": await remediations(session),
        "rhacs_manager_remediations_overdue": await remediations_overdue(session, now.date()),
        "rhacs_manager_escalations": await escalations(session),
        "rhacs_manager_risk_acceptances": await risk_acceptances(session),
        "rhacs_manager_open_cves": cve_samples,
        "rhacs_manager_cve_snapshot_date_timestamp_seconds": (
            {(): _date_timestamp(snapshot_date)} if snapshot_date is not None else {}
        ),
    }
    return metrics, await resolved_remediations(session)


def add_remediation_durations(
    metrics: BusinessMetrics,
    resolved: list[ResolvedRemediation],
    first_seen_by_cve: dict[str, datetime | None],
) -> BusinessMetrics:
    sums, counts = remediation_durations(resolved, first_seen_by_cve)
    return {
        **metrics,
        "rhacs_manager_remediation_duration_seconds_sum": sums,
        "rhacs_manager_remediation_duration_seconds_count": counts,
    }
