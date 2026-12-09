"""APScheduler background jobs: escalation checks, expiry checks, weekly digest."""

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings as app_settings
from ..database import AppSessionLocal, StackRoxSessionLocal
from ..mail import service as mail_svc
from ..metrics import BUSINESS_COLLECTOR, instrument_job
from ..models.cve_priority import CvePriority
from ..models.escalation import ESCALATION_UNIQUE_CONSTRAINT, Escalation, EscalationWarning
from ..models.global_settings import GlobalSettings
from ..models.namespace_contact import NamespaceContact
from ..models.remediation import Remediation, RemediationStatus, overdue_remediation_filters
from ..models.risk_acceptance import RiskAcceptance, RiskStatus, expiring_risk_acceptance_filters
from ..notifications import service as notif_svc
from ..services import activity_service, business_metrics
from ..services import cve_subscription_service as sub_svc
from ..services import notification_summary_service as summary_svc
from ..services.audit_service import log_action
from ..services.cve_filter_service import load_approved_suppression_rules, scoped_cve_rule_locations
from ..services.escalation_rules import (
    escalation_candidate_rows,
    level_deadlines,
    pick_matching_rule,
    stale_escalation_ids,
)

logger = logging.getLogger(__name__)
scheduler = AsyncIOScheduler(timezone="UTC")


async def _get_settings(session) -> GlobalSettings | None:
    result = await session.execute(select(GlobalSettings).limit(1))
    return result.scalar_one_or_none()


DEFAULT_DIGEST_DAY = 0  # Monday, the GlobalSettings.digest_day column default


def effective_management_email(settings: GlobalSettings | None) -> str:
    """Runtime setting from the UI, falling back to the MANAGEMENT_EMAIL env value."""
    runtime_value = (settings.management_email or "").strip() if settings else ""
    return runtime_value or app_settings.management_email.strip()


def is_digest_day(settings: GlobalSettings | None, now: datetime) -> bool:
    """Weekly digests run on the configured weekday (UTC); Monday without a settings row."""
    digest_day = settings.digest_day if settings else DEFAULT_DIGEST_DAY
    return now.weekday() == digest_day


@instrument_job("expiry_check")
async def run_expiry_check() -> None:
    """Mark risk acceptances as expired if past their expiry date."""
    logger.info("Running expiry check")
    async with AppSessionLocal() as session:
        now = datetime.utcnow()
        result = await session.execute(
            select(RiskAcceptance).where(
                RiskAcceptance.status == RiskStatus.approved,
                RiskAcceptance.expires_at != None,
                RiskAcceptance.expires_at < now,
            )
        )
        for acceptance in result.scalars().all():
            acceptance.status = RiskStatus.expired
            await log_action(
                session,
                None,
                "risk_acceptance_expired",
                "risk_acceptance",
                str(acceptance.id),
                {"old_status": RiskStatus.approved.value, "new_status": RiskStatus.expired.value},
            )
            logger.info(
                "Expired risk acceptance %s for CVE %s",
                acceptance.id,
                acceptance.cve_id,
            )
            scope = sub_svc.risk_acceptance_scope_pairs(acceptance.scope)
            if scope is None:
                async with StackRoxSessionLocal() as sx_session:
                    await sub_svc.broadcast_subscription_event(
                        session,
                        sx_session,
                        cve_id=acceptance.cve_id,
                        kind="risk_acceptance",
                        params={"status": RiskStatus.expired.value},
                        link=f"/risk-acceptances/{acceptance.id}",
                    )
            else:
                await sub_svc.broadcast_subscription_event(
                    session,
                    None,
                    cve_id=acceptance.cve_id,
                    kind="risk_acceptance",
                    params={"status": RiskStatus.expired.value},
                    link=f"/risk-acceptances/{acceptance.id}",
                    scope=scope,
                )
        await session.commit()


@instrument_job("expiry_warning")
async def run_expiry_warning() -> None:
    """Notify RA creators 7 days before risk acceptance expires."""
    logger.info("Running expiry warning check")
    async with AppSessionLocal() as session:
        now = datetime.utcnow()
        result = await session.execute(select(RiskAcceptance).where(*expiring_risk_acceptance_filters(now)))
        for acceptance in result.scalars().all():
            await notif_svc.notify_risk_expiring(session, acceptance)
        await session.commit()


def _is_escalation_duplicate(exc: IntegrityError) -> bool:
    """True only for a violation of the escalation unique constraint."""
    cause = getattr(exc.orig, "__cause__", None)
    constraint_name = getattr(cause, "constraint_name", None)
    if constraint_name is not None:
        # asyncpg reports the violated constraint by name.
        return constraint_name == ESCALATION_UNIQUE_CONSTRAINT
    # SQLite (tests) reports the column list instead of the constraint name.
    return (
        "UNIQUE constraint failed: escalations.cve_id, escalations.level, "
        "escalations.namespace, escalations.cluster_name" in str(exc.orig)
    )


async def _insert_escalation(app_session: AsyncSession, esc: Escalation) -> bool:
    """Insert ``esc`` inside a savepoint.

    Returns False when another process already inserted the same
    (cve_id, level, namespace, cluster_name); the savepoint is rolled back and
    the outer transaction stays usable. Any other integrity error is re-raised.
    """
    try:
        async with app_session.begin_nested():
            app_session.add(esc)
            await app_session.flush()
    except IntegrityError as exc:
        if not _is_escalation_duplicate(exc):
            raise
        logger.info(
            "Escalation already exists, skipping",
            extra={
                "cve_id": esc.cve_id,
                "escalation_level": esc.level,
                "namespace": esc.namespace,
                "cluster_name": esc.cluster_name,
            },
        )
        return False
    return True


def _log_escalation_candidates(
    job: str,
    cve_rows: list[dict],
    candidate_rows: list[dict],
    accepted_ids: set[str],
) -> None:
    skipped_accepted = sum(1 for row in cve_rows if row["cve_id"] in accepted_ids)
    skipped_suppressed = len(cve_rows) - skipped_accepted - len(candidate_rows)
    logger.info(
        "%s: %d location rows, %d candidates, %d skipped (approved risk acceptance), %d skipped (suppressed)",
        job,
        len(cve_rows),
        len(candidate_rows),
        skipped_accepted,
        skipped_suppressed,
        extra={
            "job": job,
            "location_rows": len(cve_rows),
            "candidates": len(candidate_rows),
            "skipped_accepted": skipped_accepted,
            "skipped_suppressed": skipped_suppressed,
        },
    )


@dataclass(frozen=True)
class EscalationEmailJob:
    """One escalation email to send after the escalation rows are committed."""

    escalation_id: UUID
    recipient: str
    email_kwargs: dict


async def _send_escalation_emails(jobs: list[EscalationEmailJob]) -> list[UUID]:
    """Send each job, isolating failures. Returns the escalation ids whose email was sent."""
    sent_ids: list[UUID] = []
    for job in jobs:
        try:
            await mail_svc.send_escalation_email(job.recipient, **job.email_kwargs)
        except Exception:
            logger.exception(
                "Failed to send escalation email for %s to %s",
                job.email_kwargs.get("cve_id"),
                job.recipient,
            )
            continue
        sent_ids.append(job.escalation_id)
    return sent_ids


@instrument_job("escalation_check")
async def run_escalation_check() -> None:
    """Check for CVEs that should be escalated based on age and settings.

    Iterates over all StackRox namespaces. Creates escalations keyed by
    (cve_id, namespace, cluster_name).
    """
    logger.info("Running escalation check")
    async with AppSessionLocal() as app_session:
        settings = await _get_settings(app_session)
        if not settings or not settings.escalation_rules:
            return

        min_cvss = float(settings.min_cvss_score) if settings.min_cvss_score else 0.0
        min_epss = float(settings.min_epss_score) if settings.min_epss_score else 0.0

        # Get all approved risk acceptance CVE IDs
        accepted_result = await app_session.execute(
            select(RiskAcceptance.cve_id).where(
                RiskAcceptance.status == RiskStatus.approved,
            )
        )
        accepted_ids = {row[0] for row in accepted_result}

        # Build always_show: prioritized CVEs + non-approved active RAs
        prio_result = await app_session.execute(select(CvePriority.cve_id))
        always_show = {row[0] for row in prio_result}
        active_ra_result = await app_session.execute(
            select(RiskAcceptance.cve_id).where(
                RiskAcceptance.status == RiskStatus.requested,
            )
        )
        always_show |= {row[0] for row in active_ra_result}

        async with StackRoxSessionLocal() as sx_session:
            from ..stackrox.queries import (
                get_affected_deployments,
                get_cves_by_namespace_detail,
                list_namespaces,
            )

            # Get all namespaces from StackRox
            all_ns_rows = await list_namespaces(sx_session)
            all_ns = [(r["namespace"], r["cluster_name"]) for r in all_ns_rows]

            if not all_ns:
                return

            # Get CVEs per (namespace, cluster) — not aggregated
            cve_rows = await get_cves_by_namespace_detail(
                sx_session,
                all_ns,
                min_cvss,
                min_epss,
                always_show,
            )
            suppression_cve_rules, suppression_component_rules = await load_approved_suppression_rules(app_session)
            candidate_rows = escalation_candidate_rows(
                cve_rows, accepted_ids, suppression_cve_rules, suppression_component_rules
            )
            _log_escalation_candidates("escalation_check", cve_rows, candidate_rows, accepted_ids)

            email_jobs: list[EscalationEmailJob] = []
            for row in candidate_rows:
                now = datetime.utcnow()

                # Strictest matching rule only (highest severity_min / epss_threshold).
                rule = pick_matching_rule(
                    settings.escalation_rules, row.get("severity", 0), float(row.get("epss_probability", 0))
                )
                if rule is None:
                    continue

                deadlines = level_deadlines(
                    rule,
                    first_seen=row.get("first_seen"),
                    fix_available_since=row.get("fix_available_since"),
                )
                triggered = [lvl for lvl, dt in deadlines.items() if dt <= now]
                if not triggered:
                    continue
                level = max(triggered)

                ns_name = row["namespace"]
                cluster = row["cluster_name"]

                # Dedup: check (cve_id, level, namespace, cluster_name)
                existing = await app_session.execute(
                    select(Escalation).where(
                        Escalation.cve_id == row["cve_id"],
                        Escalation.level == level,
                        Escalation.namespace == ns_name,
                        Escalation.cluster_name == cluster,
                    )
                )
                if existing.scalar_one_or_none():
                    continue

                esc = Escalation(
                    cve_id=row["cve_id"],
                    namespace=ns_name,
                    cluster_name=cluster,
                    level=level,
                    notified=False,
                )
                if not await _insert_escalation(app_session, esc):
                    continue

                await notif_svc.notify_escalation(app_session, row["cve_id"], ns_name, cluster, level)
                await sub_svc.broadcast_subscription_event(
                    app_session,
                    None,
                    cve_id=row["cve_id"],
                    kind="escalation",
                    params={"level": level},
                    scope=[(ns_name, cluster)],
                )

                # Fetch affected deployments for email context
                deploy_rows = await get_affected_deployments(
                    sx_session,
                    row["cve_id"],
                    [(ns_name, cluster)],
                )

                email_kwargs = dict(
                    cve_id=row["cve_id"],
                    namespace=ns_name,
                    cluster_name=cluster,
                    level=level,
                    severity=row.get("severity"),
                    cvss=row.get("cvss"),
                    epss_probability=row.get("epss_probability"),
                    deployments=deploy_rows,
                )

                # Send escalation email to namespace contact (if configured)
                contact_result = await app_session.execute(
                    select(NamespaceContact).where(
                        NamespaceContact.namespace == ns_name,
                        NamespaceContact.cluster_name == cluster,
                    )
                )
                contact = contact_result.scalar_one_or_none()
                recipient = None
                if contact:
                    recipient = contact.escalation_email
                elif app_settings.default_escalation_email:
                    recipient = app_settings.default_escalation_email
                elif effective_management_email(settings):
                    recipient = effective_management_email(settings)

                # ``notified`` stays False without a recipient or after a failed send.
                if recipient:
                    email_jobs.append(
                        EscalationEmailJob(escalation_id=esc.id, recipient=recipient, email_kwargs=email_kwargs)
                    )

        await _cleanup_stale_escalations(
            app_session, Escalation, {row["cve_id"] for row in cve_rows} | always_show, accepted_ids
        )

        await app_session.commit()

        # Emails go out only after the escalation rows are durable, so a failed
        # commit can never cause the same email to be sent again on the next run.
        sent_ids = await _send_escalation_emails(email_jobs)
        if sent_ids:
            await app_session.execute(update(Escalation).where(Escalation.id.in_(sent_ids)).values(notified=True))
            await app_session.commit()
        logger.info("Escalation check complete")


async def _cleanup_stale_escalations(
    app_session: AsyncSession,
    model: type[Escalation] | type[EscalationWarning],
    visible_cve_ids: set[str],
    accepted_cve_ids: set[str],
) -> None:
    from ..stackrox.queries.mappings import get_cve_namespace_cluster_map

    result = await app_session.execute(select(model.id, model.cve_id, model.namespace, model.cluster_name))
    rows = list(result.all())
    if not rows:
        return
    try:
        async with StackRoxSessionLocal() as sx_session:
            reported_locations = await get_cve_namespace_cluster_map(
                sx_session, sorted({row.cve_id for row in rows}), namespaces=None
            )
    except Exception:
        logger.warning(
            "Skipping stale escalation cleanup after StackRox read failure",
            extra={"table": model.__tablename__, "row_count": len(rows)},
            exc_info=True,
        )
        return
    if not reported_locations:
        logger.warning(
            "Skipping escalation location cleanup after empty StackRox read",
            extra={"table": model.__tablename__, "row_count": len(rows)},
        )
    stale_ids = stale_escalation_ids(rows, visible_cve_ids, accepted_cve_ids, reported_locations)
    if not stale_ids:
        return
    below_threshold = len(stale_escalation_ids(rows, visible_cve_ids, accepted_cve_ids, {}))
    await app_session.execute(delete(model).where(model.id.in_(stale_ids)))
    logger.info(
        "Cleaned up stale escalation rows",
        extra={
            "table": model.__tablename__,
            "below_threshold": below_threshold,
            "location_gone": len(stale_ids) - below_threshold,
        },
    )


@instrument_job("escalation_warning")
async def run_escalation_warning() -> None:
    """Email namespace contacts before a CVE escalates.

    Mirrors run_escalation_check's per-(namespace, cluster) iteration, but instead
    of firing when a level deadline is already past, it warns when the next not-yet-
    reached level falls within settings.escalation_warning_days. Deduplicated via
    the escalation_warnings table so a contact is emailed at most once per
    (cve_id, level, namespace, cluster_name).
    """
    logger.info("Running escalation warning check")
    async with AppSessionLocal() as app_session:
        settings = await _get_settings(app_session)
        if not settings or not settings.escalation_rules:
            return

        warning_days = settings.escalation_warning_days
        min_cvss = float(settings.min_cvss_score) if settings.min_cvss_score else 0.0
        min_epss = float(settings.min_epss_score) if settings.min_epss_score else 0.0

        # Approved risk acceptances are excluded from escalation entirely.
        accepted_result = await app_session.execute(
            select(RiskAcceptance.cve_id).where(
                RiskAcceptance.status == RiskStatus.approved,
            )
        )
        accepted_ids = {row[0] for row in accepted_result}

        # always_show: prioritized CVEs + non-approved active RAs bypass thresholds.
        prio_result = await app_session.execute(select(CvePriority.cve_id))
        always_show = {row[0] for row in prio_result}
        active_ra_result = await app_session.execute(
            select(RiskAcceptance.cve_id).where(
                RiskAcceptance.status == RiskStatus.requested,
            )
        )
        always_show |= {row[0] for row in active_ra_result}

        async with StackRoxSessionLocal() as sx_session:
            from ..stackrox.queries import (
                get_affected_deployments,
                get_cves_by_namespace_detail,
                list_namespaces,
            )

            all_ns_rows = await list_namespaces(sx_session)
            all_ns = [(r["namespace"], r["cluster_name"]) for r in all_ns_rows]
            if not all_ns:
                return

            cve_rows = await get_cves_by_namespace_detail(
                sx_session,
                all_ns,
                min_cvss,
                min_epss,
                always_show,
            )
            suppression_cve_rules, suppression_component_rules = await load_approved_suppression_rules(app_session)
            candidate_rows = escalation_candidate_rows(
                cve_rows, accepted_ids, suppression_cve_rules, suppression_component_rules
            )
            _log_escalation_candidates("escalation_warning", cve_rows, candidate_rows, accepted_ids)

            for row in candidate_rows:
                now = datetime.utcnow()
                ns_name = row["namespace"]
                cluster = row["cluster_name"]

                # Strictest matching rule only — must mirror run_escalation_check so
                # warnings announce the same deadlines that will actually fire.
                rule = pick_matching_rule(
                    settings.escalation_rules, row.get("severity", 0), float(row.get("epss_probability", 0))
                )
                if rule is None:
                    continue

                deadlines = level_deadlines(
                    rule,
                    first_seen=row.get("first_seen"),
                    fix_available_since=row.get("fix_available_since"),
                )

                # Next not-yet-due level for this rule (smallest level still in the future).
                candidate = None
                for lvl in sorted(deadlines):
                    if (deadlines[lvl] - now).days <= 0:
                        continue  # already due — run_escalation_check handles it
                    candidate = lvl
                    break
                if candidate is None:
                    continue

                days_until = (deadlines[candidate] - now).days
                if not (0 < days_until <= warning_days):
                    continue  # next level is beyond the warning window

                # Skip if already escalated or already warned for this exact level.
                already_escalated = await app_session.execute(
                    select(Escalation).where(
                        Escalation.cve_id == row["cve_id"],
                        Escalation.level == candidate,
                        Escalation.namespace == ns_name,
                        Escalation.cluster_name == cluster,
                    )
                )
                if already_escalated.scalar_one_or_none():
                    continue
                already_warned = await app_session.execute(
                    select(EscalationWarning).where(
                        EscalationWarning.cve_id == row["cve_id"],
                        EscalationWarning.level == candidate,
                        EscalationWarning.namespace == ns_name,
                        EscalationWarning.cluster_name == cluster,
                    )
                )
                if already_warned.scalar_one_or_none():
                    continue

                # Resolve recipient: namespace contact -> default -> management.
                contact_result = await app_session.execute(
                    select(NamespaceContact).where(
                        NamespaceContact.namespace == ns_name,
                        NamespaceContact.cluster_name == cluster,
                    )
                )
                contact = contact_result.scalar_one_or_none()
                recipient = None
                if contact:
                    recipient = contact.escalation_email
                elif app_settings.default_escalation_email:
                    recipient = app_settings.default_escalation_email
                elif effective_management_email(settings):
                    recipient = effective_management_email(settings)

                if recipient:
                    deploy_rows = await get_affected_deployments(
                        sx_session,
                        row["cve_id"],
                        [(ns_name, cluster)],
                    )
                    try:
                        await mail_svc.send_escalation_warning_email(
                            recipient,
                            cve_id=row["cve_id"],
                            namespace=ns_name,
                            cluster_name=cluster,
                            level=candidate,
                            days_until=days_until,
                            severity=row.get("severity"),
                            cvss=row.get("cvss"),
                            epss_probability=row.get("epss_probability"),
                            deployments=deploy_rows,
                        )
                    except Exception:
                        logger.exception(
                            "Failed to send escalation warning email for %s to %s",
                            row["cve_id"],
                            recipient,
                        )
                        continue  # no dedup row — retry on the next run

                # Record dedup row even if no recipient, so we don't re-evaluate daily.
                app_session.add(
                    EscalationWarning(
                        cve_id=row["cve_id"],
                        namespace=ns_name,
                        cluster_name=cluster,
                        level=candidate,
                    )
                )

        await _cleanup_stale_escalations(
            app_session, EscalationWarning, {row["cve_id"] for row in cve_rows} | always_show, accepted_ids
        )

        await app_session.commit()
        logger.info("Escalation warning check complete")


@instrument_job("remediation_overdue_check")
async def run_remediation_overdue_check() -> None:
    """Notify users about overdue remediations (target_date passed, still open/in_progress)."""
    logger.info("Running remediation overdue check")
    async with AppSessionLocal() as session:
        today = datetime.utcnow().date()
        result = await session.execute(select(Remediation).where(*overdue_remediation_filters(today)))
        for remediation in result.scalars().all():
            await notif_svc.notify_remediation_overdue(session, remediation)
        await session.commit()
    logger.info("Remediation overdue check complete")


@instrument_job("remediation_auto_resolve")
async def run_remediation_auto_resolve() -> None:
    """Auto-resolve remediations when the CVE is no longer present in the namespace."""
    logger.info("Running remediation auto-resolve")
    async with AppSessionLocal() as app_session:
        result = await app_session.execute(
            select(Remediation).where(
                Remediation.status.in_(
                    [
                        RemediationStatus.open,
                        RemediationStatus.in_progress,
                    ]
                ),
            )
        )
        active = result.scalars().all()
        if not active:
            return

        async with StackRoxSessionLocal() as sx_session:
            from ..stackrox.queries import get_affected_deployments

            for remediation in active:
                deployments = await get_affected_deployments(
                    sx_session,
                    remediation.cve_id,
                    [(remediation.namespace, remediation.cluster_name)],
                )
                if not deployments:
                    old_status = remediation.status.value
                    remediation.status = RemediationStatus.resolved
                    remediation.resolved_at = datetime.now(UTC).replace(tzinfo=None)
                    # resolved_by stays NULL: that is what marks the resolution as automatic.
                    remediation.resolved_by = None
                    await log_action(
                        app_session,
                        None,
                        "remediation_auto_resolved",
                        "remediation",
                        str(remediation.id),
                        {"old_status": old_status, "new_status": RemediationStatus.resolved.value},
                    )
                    logger.info(
                        "Auto-resolved remediation %s for CVE %s in %s/%s",
                        remediation.id,
                        remediation.cve_id,
                        remediation.namespace,
                        remediation.cluster_name,
                    )
                    await sub_svc.broadcast_subscription_event(
                        app_session,
                        None,
                        cve_id=remediation.cve_id,
                        kind="remediation",
                        params={"status": RemediationStatus.resolved.value},
                        scope=[(remediation.namespace, remediation.cluster_name)],
                    )

        await app_session.commit()
    logger.info("Remediation auto-resolve complete")


async def _send_digest() -> None:
    """Core digest logic: gather stats and send email. Called by scheduled and manual triggers."""
    async with AppSessionLocal() as app_session:
        settings = await _get_settings(app_session)
        management_email = effective_management_email(settings)
        if not management_email:
            logger.info("No management_email configured, skipping digest")
            raise ValueError("Keine Management-E-Mail konfiguriert")
        min_cvss = float(settings.min_cvss_score) if settings and settings.min_cvss_score else 0.0
        min_epss = float(settings.min_epss_score) if settings and settings.min_epss_score else 0.0

        # Build always_show from priorities and active RAs
        prio_result = await app_session.execute(select(CvePriority.cve_id))
        always_show: set[str] = {row[0] for row in prio_result}
        active_ra_result = await app_session.execute(
            select(RiskAcceptance.cve_id).where(
                RiskAcceptance.status.in_([RiskStatus.requested, RiskStatus.approved]),
            )
        )
        always_show |= {row[0] for row in active_ra_result}

        async with StackRoxSessionLocal() as sx_session:
            from ..stackrox.queries import get_all_cves

            cves = await get_all_cves(sx_session, min_cvss, min_epss, always_show)

            # Risk acceptances with status == requested
            open_ra_result = await app_session.execute(
                select(func.count()).select_from(RiskAcceptance).where(RiskAcceptance.status == RiskStatus.requested)
            )
            open_ra = open_ra_result.scalar() or 0

            # Active escalations
            esc_count_result = await app_session.execute(select(func.count()).select_from(Escalation))
            pending_escalations = esc_count_result.scalar() or 0

            # Remediation stats
            now = datetime.utcnow()
            today_date = now.date()
            seven_days_ago = now - timedelta(days=7)

            rem_open_result = await app_session.execute(
                select(func.count())
                .select_from(Remediation)
                .where(
                    Remediation.status.in_([RemediationStatus.open, RemediationStatus.in_progress]),
                )
            )
            remediations_open = rem_open_result.scalar() or 0

            rem_overdue_result = await app_session.execute(
                select(func.count())
                .select_from(Remediation)
                .where(
                    Remediation.status.in_([RemediationStatus.open, RemediationStatus.in_progress]),
                    Remediation.target_date != None,
                    Remediation.target_date < today_date,
                )
            )
            remediations_overdue = rem_overdue_result.scalar() or 0

            rem_resolved_result = await app_session.execute(
                select(func.count()).select_from(Remediation).where(Remediation.resolved_at >= seven_days_ago)
            )
            remediations_resolved_7d = rem_resolved_result.scalar() or 0

            # Derive CVE stats from the fetched list
            severity_dist = {4: 0, 3: 0, 2: 0, 1: 0}
            for c in cves:
                sev = c.get("severity", 1)
                if sev in severity_dist:
                    severity_dist[sev] += 1

            new_cves_7d = sum(1 for c in cves if c.get("first_seen") and c["first_seen"] >= seven_days_ago)

            top_epss_cves = sorted(
                [c for c in cves if c.get("epss_probability", 0) > 0.1],
                key=lambda c: c.get("epss_probability", 0),
                reverse=True,
            )[:5]

            stats = {
                "total_cves": len(cves),
                "critical_cves": severity_dist[4],
                "important_cves": severity_dist[3],
                "fixable_cves": sum(1 for c in cves if c.get("fixable")),
                "new_cves_7d": new_cves_7d,
                "severity_dist": severity_dist,
                "top_epss_cves": [
                    {
                        "cve_id": c["cve_id"],
                        "severity": c.get("severity", 0),
                        "cvss": round(c.get("cvss", 0), 1),
                        "epss_probability": c.get("epss_probability", 0),
                        "fixable": bool(c.get("fixable")),
                        "affected_deployments": c.get("affected_deployments", 0),
                    }
                    for c in top_epss_cves
                ],
                "open_risk_acceptances": open_ra,
                "pending_escalations": pending_escalations,
                "remediations_open": remediations_open,
                "remediations_overdue": remediations_overdue,
                "remediations_resolved_7d": remediations_resolved_7d,
            }
            await mail_svc.send_weekly_digest(management_email, stats)


@instrument_job("weekly_digest")
async def run_weekly_digest() -> None:
    """Send weekly CVE digest email to management_email (scheduled, checks day-of-week)."""
    logger.info("Running weekly digest")
    async with AppSessionLocal() as app_session:
        settings = await _get_settings(app_session)
        if not is_digest_day(settings, datetime.now(UTC)):
            return
    try:
        await _send_digest()
    except Exception:
        logger.exception("Scheduled weekly digest failed")


async def run_digest_now() -> None:
    """Send digest immediately, skipping the day-of-week check. For manual triggers."""
    logger.info("Manual digest send triggered")
    await _send_digest()


@instrument_job("team_cve_alerts")
async def run_team_cve_alerts() -> None:
    """Notify team members about CVEs newly critical or prioritized in their namespaces."""
    from ..services import team_notifications

    logger.info("Running team CVE alerts")
    async with AppSessionLocal() as app_db, StackRoxSessionLocal() as sx_db:
        await team_notifications.run_team_cve_alerts(app_db, sx_db)


@instrument_job("cve_subscription_diff")
async def run_cve_subscription_diff() -> None:
    """Hourly: diff subscribed CVEs against StackRox and notify each subscriber."""
    logger.info("Running CVE subscription diff")
    async with AppSessionLocal() as app_db, StackRoxSessionLocal() as sx_db:
        await sub_svc.run_subscription_diff(app_db, sx_db)


@instrument_job("activity_collection")
async def run_activity_collection() -> None:
    """Every 10 s: sample ACS deployments/images and store activity console events."""
    async with AppSessionLocal() as app_db:
        await activity_service.collect_activity(app_db)


@instrument_job("cve_subscription_email")
async def run_cve_subscription_email() -> None:
    """Daily opt-in summary email of subscription events (counts and one link only)."""
    logger.info("Running CVE subscription summary email")
    async with AppSessionLocal() as app_db:
        await sub_svc.run_subscription_email_digest(app_db)


@instrument_job("notification_summary")
async def run_notification_summary() -> None:
    """Daily opt-in summary email of in-app-only notifications (counts and links only)."""
    logger.info("Running notification summary email")
    async with AppSessionLocal() as app_db:
        await summary_svc.run_notification_summary(app_db)


@instrument_job("team_digest")
async def run_team_digest() -> None:
    """Weekly opt-in team digest per user (same weekday as the management digest)."""

    async with AppSessionLocal() as app_db:
        settings = await _get_settings(app_db)
        if not is_digest_day(settings, datetime.now(UTC)):
            return
    await run_team_digest_now()


async def run_team_digest_now() -> None:
    """Send the team digest immediately, skipping the day-of-week check. For manual triggers."""
    from ..services import team_notifications

    logger.info("Running team digest")
    async with AppSessionLocal() as app_db, StackRoxSessionLocal() as sx_db:
        await team_notifications.run_team_digest(app_db, sx_db)


@instrument_job("cve_snapshot")
async def run_cve_snapshot() -> None:
    """Store daily CVE counts per namespace for the dashboard history chart."""
    from types import SimpleNamespace

    from ..models.cve_snapshot import CveSnapshot
    from ..services.cve_filter_service import compute_suppression_sets, threshold_bypass_ids
    from ..stackrox import queries as sx

    logger.info("Running CVE snapshot")
    today = datetime.utcnow().date()

    async with AppSessionLocal() as app_db, StackRoxSessionLocal() as sx_db:
        settings = await _get_settings(app_db)
        min_cvss = float(settings.min_cvss_score) if settings else 0.0
        min_epss = float(settings.min_epss_score) if settings else 0.0

        prio_result = await app_db.execute(select(CvePriority.cve_id))
        ra_result = await app_db.execute(
            select(RiskAcceptance.cve_id).where(RiskAcceptance.status.in_([RiskStatus.requested, RiskStatus.approved]))
        )
        always_show = threshold_bypass_ids(prio_result.scalars().all(), ra_result.scalars().all())

        all_cves = await sx.get_all_cves(sx_db, 0.0, 0.0, set())
        org_user = SimpleNamespace(can_see_all_namespaces=True, has_namespaces=True, is_sec_team=True)
        suppressed, _ = await compute_suppression_sets(app_db, sx_db, org_user, [c["cve_id"] for c in all_cves], None)

        # Namespace-scoped CVE rules hide a CVE only in their target locations.
        cve_rules, _ = await load_approved_suppression_rules(app_db)
        rows = await sx.get_snapshot_counts(
            sx_db, min_cvss, min_epss, always_show, suppressed, scoped_cve_rule_locations(cve_rules)
        )

        # Idempotent per day: replace today's snapshot on re-run.
        await app_db.execute(delete(CveSnapshot).where(CveSnapshot.snapshot_date == today))
        for r in rows:
            app_db.add(
                CveSnapshot(
                    snapshot_date=today,
                    cluster_name=r["cluster_name"],
                    namespace=r["namespace"],
                    severity=int(r["severity"] or 0),
                    count_total=int(r["count_total"]),
                    count_visible=int(r["count_visible"]),
                )
            )
        # Retention: keep 400 days.
        cutoff = today - timedelta(days=400)
        await app_db.execute(delete(CveSnapshot).where(CveSnapshot.snapshot_date < cutoff))
        await app_db.commit()
        logger.info("CVE snapshot stored: %d rows for %s", len(rows), today)


@instrument_job("business_metrics")
async def run_business_metrics() -> None:
    """Recompute the business KPIs and publish them on the business metrics port.

    A failure leaves the previously published snapshot (and its last-success
    timestamp) in place; instrument_job counts the failure.
    """
    from ..stackrox import queries as sx

    now = datetime.now(UTC).replace(tzinfo=None)
    async with AppSessionLocal() as app_db:
        metrics, resolved = await business_metrics.collect_app_metrics(app_db, now)
    first_seen_by_cve: dict[str, datetime | None] = {}
    if resolved:
        async with StackRoxSessionLocal() as sx_db:
            cve_info = await sx.get_cve_severity_and_first_seen(sx_db, sorted({item.cve_id for item in resolved}))
        first_seen_by_cve = {cve_id: first_seen for cve_id, (_severity, first_seen) in cve_info.items()}
    metrics = business_metrics.add_remediation_durations(metrics, resolved, first_seen_by_cve)
    BUSINESS_COLLECTOR.publish(metrics, time.time())
    logger.info(
        "Business metrics refreshed",
        extra={
            "series": sum(len(samples) for samples in metrics.values()),
            "resolved_remediations": len(resolved),
        },
    )


def setup_scheduler() -> AsyncIOScheduler:
    scheduler.add_job(
        run_expiry_check,
        "cron",
        hour=1,
        minute=0,
        id="expiry_check",
    )
    scheduler.add_job(
        run_expiry_warning,
        "cron",
        hour=7,
        minute=30,
        id="expiry_warning",
    )
    scheduler.add_job(
        run_escalation_warning,
        "cron",
        hour=7,
        minute=45,
        id="escalation_warning",
    )
    scheduler.add_job(
        run_escalation_check,
        "cron",
        hour=8,
        minute=0,
        id="escalation_check",
    )
    scheduler.add_job(
        run_weekly_digest,
        "cron",
        hour=7,
        minute=0,
        id="weekly_digest",
    )
    scheduler.add_job(
        run_remediation_overdue_check,
        "cron",
        hour=8,
        minute=30,
        id="remediation_overdue_check",
    )
    scheduler.add_job(
        run_remediation_auto_resolve,
        "cron",
        hour=9,
        minute=0,
        id="remediation_auto_resolve",
    )
    scheduler.add_job(
        run_cve_snapshot,
        "cron",
        hour=2,
        minute=0,
        id="cve_snapshot",
    )
    scheduler.add_job(
        run_team_cve_alerts,
        "cron",
        hour=2,
        minute=30,
        id="team_cve_alerts",
    )
    scheduler.add_job(
        run_team_digest,
        "cron",
        hour=7,
        minute=15,
        id="team_digest",
    )
    scheduler.add_job(
        run_cve_subscription_diff,
        "cron",
        minute=10,
        id="cve_subscription_diff",
    )
    scheduler.add_job(
        run_cve_subscription_email,
        "cron",
        hour=7,
        minute=20,
        id="cve_subscription_email",
    )
    scheduler.add_job(
        run_activity_collection,
        "interval",
        seconds=10,
        id="activity_collection",
        max_instances=1,
        coalesce=True,
    )
    # After the overdue check (08:30) and auto-resolve (09:00), so live counts are current.
    scheduler.add_job(
        run_notification_summary,
        "cron",
        hour=9,
        minute=15,
        id="notification_summary",
    )
    if app_settings.business_metrics_enabled:
        scheduler.add_job(
            run_business_metrics,
            "interval",
            minutes=5,
            id="business_metrics",
            next_run_time=datetime.now(UTC),
            max_instances=1,
            coalesce=True,
        )
    return scheduler
