import asyncio
from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.middleware import CurrentUser, get_current_user
from ..database import AppSessionLocal, StackRoxSessionLocal
from ..deps import get_app_db
from ..models.cve_priority import CvePriority
from ..models.global_settings import GlobalSettings
from ..models.risk_acceptance import RiskAcceptance, RiskStatus
from ..schemas.cve import CveListItem, SeverityLevel
from ..schemas.dashboard import (
    AgingBucket,
    ClusterHeatmapRow,
    CveHistoryPoint,
    CveTrendPoint,
    DashboardData,
    EpssMatrixPoint,
    FixabilityCount,
    FixFirstExcluded,
    MttrSeverity,
    NamespaceCveCount,
    RiskAcceptancePipeline,
    SeverityCount,
)
from ..services.cve_alias_service import enrich_aliases
from ..services.cve_filter_service import (
    compute_remediation_status,
    compute_suppression_sets,
    load_applicable_acceptances,
    require_threat_signals,
    resolve_view_thresholds,
    threshold_bypass_ids,
)
from ..services.dashboard_aggregates import summarize_cves, summarize_locations, summarize_trend, trend_cutoff
from ..services.escalation_preview import compute_upcoming_escalations
from ..services.escalation_workspace import count_active_workspace
from ..services.mttr_service import mttr_by_severity
from ..services.risk_acceptance_service import user_can_access_ra
from ..services.ui_requests import is_ui_request
from ..stackrox import queries as sx
from ..stackrox import ui_snapshots
from ..stackrox.effective_scores import effective_cve_scores
from ..stackrox.queries.ui_dashboard import get_dashboard_locations
from ..stackrox.threat_signals import ThreatSignals
from ._scope import narrow_namespaces

# Limit concurrent StackRox DB sessions to avoid exhausting Central DB's
# max_connections (100, shared with StackRox itself). The semaphore is per
# process and shared by all dashboard requests of that process: a process holds
# at most 3 guarded sessions plus, per running dashboard request, the unguarded
# initial CVE-list session and the short MTTR severity lookup.
# Measured 2026-12-09 (sec team, org-wide, 4-core local DB): limits 2-7 all took
# ~30 s because the chart queries saturate the DB CPU; only 1 was slower. A
# higher limit costs Central connections (and nears the engine pool's 3+5)
# without gaining speed.
_stackrox_semaphore = asyncio.Semaphore(3)

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


async def _get_settings(session: AsyncSession) -> GlobalSettings | None:
    result = await session.execute(select(GlobalSettings).limit(1))
    return result.scalar_one_or_none()


def _is_fix_overdue(fa: datetime | None, cutoff: datetime) -> bool:
    if fa is None:
        return False
    fa_aware = fa if fa.tzinfo else fa.replace(tzinfo=UTC)
    return fa_aware <= cutoff


def bucket_trend_weekly(rows: list[dict], today: date, days: int = 90) -> list[dict]:
    """Zero-filled Monday buckets covering the requested discovery window."""
    start = today - timedelta(days=days)
    monday = start - timedelta(days=start.weekday())
    buckets: dict[str, dict] = {}
    while monday <= today:
        key = monday.isoformat()
        buckets[key] = {"date": key, "critical": 0, "important": 0, "moderate": 0, "low": 0}
        monday += timedelta(days=7)
    for row in rows:
        day = date.fromisoformat(row["date"])
        key = (day - timedelta(days=day.weekday())).isoformat()
        if key not in buckets:
            continue
        for severity in ("critical", "important", "moderate", "low"):
            buckets[key][severity] += row.get(severity, 0)
    return list(buckets.values())


def _enrich_cves(
    cves: list[dict],
    priorities: dict,
    acceptances: dict,
    signals: ThreatSignals,
) -> list[CveListItem]:
    items = []
    for c in cves:
        p = priorities.get(c["cve_id"])
        a = acceptances.get(c["cve_id"])
        signal = signals.get(c["cve_id"])
        items.append(
            CveListItem(
                cve_id=c["cve_id"],
                severity=SeverityLevel(c.get("severity", 0)),
                cvss=float(c.get("cvss", 0)),
                epss_probability=float(c.get("epss_probability", 0)),
                impact_score=float(c.get("impact_score", 0)),
                fixable=bool(c.get("fixable", False)),
                fixed_by=c.get("fixed_by"),
                affected_images=int(c.get("affected_images", 0)),
                affected_deployments=int(c.get("affected_deployments", 0)),
                first_seen=c.get("first_seen"),
                published_on=c.get("published_on"),
                fix_available_since=c.get("fix_available_since"),
                has_priority=p is not None,
                priority_level=p.priority.value if p else None,
                priority_deadline=p.deadline if p else None,
                has_risk_acceptance=a is not None,
                risk_acceptance_status=a.status.value if a else None,
                risk_acceptance_id=str(a.id) if a else None,
                is_kev=signal.is_kev,
                known_ransomware_campaign=signal.known_ransomware_campaign,
            )
        )
    return items


FIX_FIRST_LIMIT = 10


def fix_first_key(item: CveListItem) -> tuple:
    """Fix-first rank: manual priority, fixable, ransomware, KEV, severity, EPSS, CVE id.

    Severity ranks before EPSS: EPSS is a continuous value, so ranking it first would
    let a tiny EPSS difference push a critical CVE below a low one.
    Only an explicit ``True`` flag ranks higher; ``False`` and unknown (``None``)
    rank the same and are never compared directly.
    """
    return (
        not item.has_priority,
        not item.fixable,
        item.known_ransomware_campaign is not True,
        item.is_kev is not True,
        -item.severity.value,
        -item.epss_probability,
        item.cve_id,
    )


def select_fix_first(
    items: list[CveListItem],
    min_cvss: float,
    min_epss: float,
    always_show: set[str],
) -> tuple[list[CveListItem], FixFirstExcluded]:
    """Top fix-first CVEs (never risk-accepted, always above the global thresholds)
    plus how many visible CVEs each rule left out.

    The list ignores the per-request ``ignore_thresholds`` opt-out so noise CVEs
    never crowd out actionable ones. ``always_show`` CVEs bypass the floor exactly
    like in ``VISIBILITY_HAVING``. The exclusion counts let the UI explain an empty
    list instead of hiding it.
    """
    candidates: list[CveListItem] = []
    risk_accepted = 0
    below_threshold = 0
    for item in items:
        if item.has_risk_acceptance:
            risk_accepted += 1
        elif item.cve_id in always_show or (item.cvss >= min_cvss and item.epss_probability >= min_epss):
            candidates.append(item)
        else:
            below_threshold += 1
    ranked = sorted(candidates, key=fix_first_key)[:FIX_FIRST_LIMIT]
    return ranked, FixFirstExcluded(risk_accepted=risk_accepted, below_threshold=below_threshold)


def count_flagged(cve_ids: list[str], signals: ThreatSignals) -> tuple[int, int]:
    """(KEV, ransomware) counts over ``cve_ids``.

    Callers pass the current dashboard set (suppressed and fully remediated CVEs
    already removed), so the counts match the default /cves drilldown
    (``kev_only`` / ``ransomware_only``).
    """
    kev = sum(1 for cve_id in cve_ids if signals.get(cve_id).is_kev is True)
    ransomware = sum(1 for cve_id in cve_ids if signals.get(cve_id).known_ransomware_campaign is True)
    return kev, ransomware


# -- Helpers that open their own StackRox session for parallel execution --


async def _sx_severity_distribution(
    ns: list[tuple[str, str]] | None,
    min_cvss: float,
    min_epss: float,
    always_show: set[str],
    exclude: set[str],
) -> list[dict]:
    async with _stackrox_semaphore, StackRoxSessionLocal() as db:
        return await sx.get_severity_distribution(
            db,
            ns,
            min_cvss=min_cvss,
            min_epss=min_epss,
            always_show_cve_ids=always_show,
            exclude_cve_ids=exclude,
        )


async def _sx_cves_per_namespace(
    ns: list[tuple[str, str]] | None,
    min_cvss: float,
    min_epss: float,
    always_show: set[str],
    exclude: set[str],
) -> list[dict]:
    async with _stackrox_semaphore, StackRoxSessionLocal() as db:
        return await sx.get_cves_per_namespace(
            db,
            ns,
            min_cvss=min_cvss,
            min_epss=min_epss,
            always_show_cve_ids=always_show,
            exclude_cve_ids=exclude,
        )


async def _sx_cve_trend(
    ns: list[tuple[str, str]] | None,
    min_cvss: float,
    min_epss: float,
    always_show: set[str],
    exclude: set[str],
) -> list[dict]:
    async with _stackrox_semaphore, StackRoxSessionLocal() as db:
        return await sx.get_cve_trend(
            db,
            ns,
            min_cvss=min_cvss,
            min_epss=min_epss,
            always_show_cve_ids=always_show,
            exclude_cve_ids=exclude,
        )


async def _sx_epss_risk_matrix(
    ns: list[tuple[str, str]] | None,
    min_cvss: float,
    min_epss: float,
    always_show: set[str],
    exclude: set[str],
) -> list[dict]:
    async with _stackrox_semaphore, StackRoxSessionLocal() as db:
        return await sx.get_epss_risk_matrix(
            db,
            ns,
            min_cvss=min_cvss,
            min_epss=min_epss,
            always_show_cve_ids=always_show,
            exclude_cve_ids=exclude,
        )


async def _sx_cluster_heatmap(
    ns: list[tuple[str, str]] | None,
    min_cvss: float,
    min_epss: float,
    always_show: set[str],
    exclude: set[str],
) -> list[dict]:
    async with _stackrox_semaphore, StackRoxSessionLocal() as db:
        return await sx.get_cluster_heatmap(
            db,
            ns,
            min_cvss=min_cvss,
            min_epss=min_epss,
            always_show_cve_ids=always_show,
            exclude_cve_ids=exclude,
        )


async def _sx_cve_aging(
    ns: list[tuple[str, str]] | None,
    min_cvss: float,
    min_epss: float,
    always_show: set[str],
    exclude: set[str],
) -> list[dict]:
    async with _stackrox_semaphore, StackRoxSessionLocal() as db:
        return await sx.get_cve_aging(
            db,
            ns,
            min_cvss=min_cvss,
            min_epss=min_epss,
            always_show_cve_ids=always_show,
            exclude_cve_ids=exclude,
        )


async def _sx_fixability_breakdown(
    ns: list[tuple[str, str]] | None,
    min_cvss: float,
    min_epss: float,
    always_show: set[str],
    exclude: set[str],
) -> dict:
    async with _stackrox_semaphore, StackRoxSessionLocal() as db:
        return await sx.get_fixability_breakdown(
            db,
            ns,
            min_cvss=min_cvss,
            min_epss=min_epss,
            always_show_cve_ids=always_show,
            exclude_cve_ids=exclude,
        )


async def _cve_history(
    ns_list: list[tuple[str, str]] | None,
    use_visible_counts: bool,
    days: int = 90,
) -> list[CveHistoryPoint]:
    """Aggregate stored snapshots into a per-day severity series.

    ns_list None => use the org-wide '*' rows (exact, deduped across namespaces).
    Otherwise sum the user's namespace rows (a CVE present in several visible
    namespaces counts once per namespace, same semantics as NamespaceBreakdown).
    """
    from collections import defaultdict

    from ..models.cve_snapshot import CveSnapshot

    since = datetime.now(UTC).date() - timedelta(days=days)
    async with AppSessionLocal() as db:
        q = select(
            CveSnapshot.snapshot_date,
            CveSnapshot.severity,
            func.sum(CveSnapshot.count_visible if use_visible_counts else CveSnapshot.count_total),
        ).where(CveSnapshot.snapshot_date >= since)
        if ns_list is None:
            q = q.where(CveSnapshot.namespace == "*")
        else:
            q = q.where(
                CveSnapshot.namespace != "*",
                tuple_(CveSnapshot.namespace, CveSnapshot.cluster_name).in_(ns_list),
            )
        q = q.group_by(CveSnapshot.snapshot_date, CveSnapshot.severity)
        rows = (await db.execute(q)).all()

    by_date: dict = defaultdict(lambda: {"critical": 0, "important": 0, "moderate": 0, "low": 0, "unknown": 0})
    sev_key = {4: "critical", 3: "important", 2: "moderate", 1: "low", 0: "unknown"}
    for snapshot_date, severity, count in rows:
        by_date[snapshot_date][sev_key.get(severity, "unknown")] += int(count or 0)
    return [CveHistoryPoint(date=str(d), **v) for d, v in sorted(by_date.items())]


async def _empty_mttr() -> list[MttrSeverity]:
    return []


async def _ui_location_and_trend(
    namespaces: list[tuple[str, str]] | None,
    min_cvss: float,
    min_epss: float,
    always_show: set[str],
    exclude: set[str],
) -> tuple[list[dict], list[dict], list[dict]]:
    if namespaces == []:
        return [], [], []
    scores = await effective_cve_scores()
    locations = ui_snapshots.get_snapshot(ui_snapshots.LOCATIONS) if namespaces is None else None
    if locations is None:
        async with _stackrox_semaphore, StackRoxSessionLocal() as db:
            location_rows = await get_dashboard_locations(db, namespaces)
    else:
        location_rows = locations.rows
    namespace_rows, heatmap_rows = summarize_locations(location_rows, scores, min_cvss, min_epss, always_show, exclude)

    since = trend_cutoff(ui_snapshots.TREND_DAYS)
    trend = ui_snapshots.get_snapshot(ui_snapshots.TREND) if namespaces is None else None
    if (
        trend is None
        or trend.trend_since is None
        or not (0 <= (since - trend.trend_since).total_seconds() < ui_snapshots.MAX_AGE_SECONDS)
    ):
        trend_rows = await _sx_cve_trend(namespaces, min_cvss, min_epss, always_show, exclude)
    else:
        trend_rows = summarize_trend(trend.rows, scores, since, min_cvss, min_epss, always_show, exclude)
    return namespace_rows, heatmap_rows, trend_rows


async def _upcoming_escalations(
    namespaces: list[tuple[str, str]] | None,
    settings: GlobalSettings | None,
    use_ui_snapshot: bool = False,
) -> list:
    if not settings:
        return []
    async with _stackrox_semaphore, StackRoxSessionLocal() as sx_db, AppSessionLocal() as app_db:
        return await compute_upcoming_escalations(sx_db, app_db, namespaces, settings, use_ui_snapshot=use_ui_snapshot)


async def _ra_pipeline(current_user: CurrentUser) -> RiskAcceptancePipeline:
    """Risk acceptances per status. Sec team counts all; other users count only
    those they can access, so ``requested`` matches ``stat_open_risk_acceptances``."""
    async with AppSessionLocal() as db:
        result = await db.execute(select(RiskAcceptance))
        rows = result.scalars().all()
    counts = {"requested": 0, "approved": 0, "rejected": 0, "expired": 0}
    for ra in rows:
        if ra.status.value not in counts:
            continue
        if current_user.is_sec_team or user_can_access_ra(current_user, ra):
            counts[ra.status.value] += 1
    return RiskAcceptancePipeline(**counts)


@router.get("", response_model=DashboardData)
async def dashboard(
    cluster: str | None = Query(None),
    namespace: str | None = Query(None),
    ignore_thresholds: bool = Query(False),
    current_user: CurrentUser = Depends(get_current_user),
    app_db: AsyncSession = Depends(get_app_db),
    use_ui_snapshot: bool = Depends(is_ui_request),
) -> DashboardData:
    settings = await _get_settings(app_db)
    min_cvss, min_epss = resolve_view_thresholds(current_user, settings, ignore_thresholds)

    has_scope = cluster is not None or namespace is not None

    if current_user.can_see_all_namespaces:
        if has_scope:
            async with StackRoxSessionLocal() as sx_db:
                all_ns = await sx.list_namespaces(sx_db)
            namespaces: list[tuple[str, str]] = narrow_namespaces(
                [(r["namespace"], r["cluster_name"]) for r in all_ns],
                cluster,
                namespace,
            )
        else:
            namespaces = []  # empty = all for sec team
    else:
        if not current_user.has_namespaces:
            return DashboardData(
                stat_total_cves=0,
                stat_escalations=0,
                stat_upcoming_escalations=0,
                stat_fixable_critical_cves=0,
                stat_open_risk_acceptances=0,
                stat_fix_overdue_cves=0,
                stat_in_remediation=0,
                stat_kev_cves=0,
                stat_ransomware_cves=0,
                fix_overdue_threshold_days=settings.fix_overdue_threshold_days if settings else 30,
                severity_distribution=[],
                cves_per_namespace=[],
                priority_cves=[],
                high_epss_cves=[],
                cve_trend=[],
                epss_matrix=[],
                cluster_heatmap=[],
                aging_distribution=[],
                risk_acceptance_pipeline=RiskAcceptancePipeline(requested=0, approved=0, rejected=0, expired=0),
                fixability_breakdown=FixabilityCount(fixable=0, unfixable=0),
                cve_history=[],
                mttr_by_severity=[],
                fix_first_cves=[],
                fix_first_excluded=FixFirstExcluded(risk_accepted=0, below_threshold=0),
            )
        namespaces = narrow_namespaces(current_user.namespaces, cluster, namespace)

    org_wide = current_user.can_see_all_namespaces and not has_scope
    ns_list_for_queries = None if org_wide else namespaces
    upcoming_ns = namespaces if (has_scope or not current_user.can_see_all_namespaces) else None

    # These panels need neither the CVE list nor suppression or remediation
    # status, so they run alongside the serial CVE-list phase below. Each opens
    # its own sessions and never touches the request's app_db.
    independent_panels = asyncio.gather(
        _cve_history(ns_list_for_queries, use_visible_counts=not (current_user.is_sec_team or ignore_thresholds)),
        _upcoming_escalations(upcoming_ns, settings, use_ui_snapshot is True and org_wide),
        _ra_pipeline(current_user),
        mttr_by_severity(ns_list_for_queries) if current_user.is_sec_team else _empty_mttr(),
    )
    try:
        # Get prioritized CVEs (always shown)
        prio_result = await app_db.execute(select(CvePriority))
        priorities = {p.cve_id: p for p in prio_result.scalars().all()}

        # Apply acceptances only where their scope overlaps the selected namespaces.
        ra_pairs = None if org_wide else namespaces
        acceptances = await load_applicable_acceptances(app_db, ra_pairs)

        # One snapshot for the whole request labels the CVE lists and the KEV/ransomware
        # stat cards. Threat signals never bypass the CVSS/EPSS floor.
        signals = await require_threat_signals()
        always_show = threshold_bypass_ids(priorities.keys(), acceptances.keys())

        # Open a dedicated StackRox session for the initial CVE query and release
        # it before the parallel phase so we don't hold an idle connection during
        # asyncio.gather (which opens its own sessions via the semaphore).
        ui_view = use_ui_snapshot is True
        age_columns = {"include_age_origin": True} if ui_view else {}
        async with StackRoxSessionLocal() as sx_db:
            if org_wide:
                cves = await ui_snapshots.get_cached_cves(min_cvss, min_epss, always_show) if ui_view else None
                if cves is None:
                    cves = await sx.get_all_cves(sx_db, min_cvss, min_epss, always_show, **age_columns)
            else:
                cves = await sx.get_cves_for_namespaces(
                    sx_db, namespaces, min_cvss, min_epss, always_show, **age_columns
                )

            # Drop CVEs fully covered by approved suppression rules so dashboard panels
            # match the default /cves list (show_suppressed=False). The same set is fed
            # into every chart query below to keep all panels internally consistent.
            suppressed_cve_ids, _ = await compute_suppression_sets(
                app_db,
                sx_db,
                current_user,
                [c["cve_id"] for c in cves],
                ns_list_for_queries,
            )
            if suppressed_cve_ids:
                cves = [c for c in cves if c["cve_id"] not in suppressed_cve_ids]

            # Same classification as the default /cves list: CVEs whose every currently
            # affected pair in this scope has a terminal remediation are not current and
            # leave every counter, list and chart below. Partial coverage stays visible.
            rem_status = await compute_remediation_status(
                app_db, sx_db, [c["cve_id"] for c in cves], ns_list_for_queries
            )
            remediated_cve_ids = {cve_id for cve_id, status in rem_status.items() if status == "remediated"}
            if remediated_cve_ids:
                cves = [c for c in cves if c["cve_id"] not in remediated_cve_ids]
            chart_exclude_cve_ids = suppressed_cve_ids | remediated_cve_ids

        enriched = _enrich_cves(cves, priorities, acceptances, signals)
        stat_kev_cves, stat_ransomware_cves = count_flagged([c["cve_id"] for c in cves], signals)

        # Stat cards
        total = len(cves)
        stat_in_remediation = sum(1 for c in cves if rem_status.get(c["cve_id"]) == "in_progress")
        fixable_critical = sum(1 for c in cves if c.get("severity") == 4 and c.get("fixable"))

        fix_overdue_threshold_days = settings.fix_overdue_threshold_days if settings else 30
        fix_overdue_cutoff = datetime.now(UTC) - timedelta(days=fix_overdue_threshold_days)
        fix_overdue = sum(1 for c in cves if _is_fix_overdue(c.get("fix_available_since"), fix_overdue_cutoff))

        # Escalation count: current highest-level cases per (cve_id, cluster, namespace),
        # scope-narrowed. Matches the /escalations/active/search workspace semantics.
        escalations = await count_active_workspace(
            app_db,
            can_see_all=current_user.can_see_all_namespaces,
            namespaces=namespaces,
            cluster=cluster,
            namespace=namespace,
        )

        # Open risk acceptances: sec team sees the global count; regular users only
        # count RAs they can actually see in the /risk-acceptances list.
        if current_user.is_sec_team:
            open_ra_result = await app_db.execute(
                select(func.count(RiskAcceptance.id)).where(RiskAcceptance.status == RiskStatus.requested)
            )
            open_ra = open_ra_result.scalar() or 0
        else:
            open_ra_rows = await app_db.execute(
                select(RiskAcceptance).where(RiskAcceptance.status == RiskStatus.requested)
            )
            open_ra = sum(1 for ra in open_ra_rows.scalars().all() if user_can_access_ra(current_user, ra))

        if ui_view:
            chart_cves = [cve for cve in cves if cve["cve_id"] not in chart_exclude_cve_ids]
            sev_dist, matrix_rows, aging_rows, fixability_data = summarize_cves(
                chart_cves, empty_scope=ns_list_for_queries == []
            )
            ns_counts, heatmap_rows, trend = await _ui_location_and_trend(
                ns_list_for_queries, min_cvss, min_epss, always_show, chart_exclude_cve_ids
            )
        else:
            chart_args = (ns_list_for_queries, min_cvss, min_epss, always_show, chart_exclude_cve_ids)
            (sev_dist, ns_counts, trend, matrix_rows, heatmap_rows, aging_rows, fixability_data) = await asyncio.gather(
                _sx_severity_distribution(*chart_args),
                _sx_cves_per_namespace(*chart_args),
                _sx_cve_trend(*chart_args),
                _sx_epss_risk_matrix(*chart_args),
                _sx_cluster_heatmap(*chart_args),
                _sx_cve_aging(*chart_args),
                _sx_fixability_breakdown(*chart_args),
            )
    except BaseException:
        # Stop the panels and wait for them, so no session outlives the request.
        independent_panels.cancel()
        await asyncio.gather(independent_panels, return_exceptions=True)
        raise
    cve_history_data, upcoming_escalations, risk_acceptance_pipeline, mttr_data = await independent_panels

    epss_matrix = [
        EpssMatrixPoint(
            cve_id=r["cve_id"],
            cvss=float(r["cvss"]),
            epss=float(r["epss"]),
            severity=SeverityLevel(r["severity"]),
            fixable=bool(r.get("fixable", False)),
            is_kev=signals.get(r["cve_id"]).is_kev,
            known_ransomware_campaign=signals.get(r["cve_id"]).known_ransomware_campaign,
        )
        for r in matrix_rows
    ]
    await enrich_aliases(app_db, [*enriched, *epss_matrix])
    cluster_heatmap = [ClusterHeatmapRow(**r) for r in heatmap_rows]
    aging_distribution = [AgingBucket(bucket=r["bucket"], count=r["count"]) for r in aging_rows]

    # Deduplicate by cve_id (same CVE can appear across multiple images).
    # Keep the entry with the highest epss_probability for each unique CVE.
    seen_cve_ids: dict[str, CveListItem] = {}
    for item in enriched:
        if item.cve_id not in seen_cve_ids or item.epss_probability > seen_cve_ids[item.cve_id].epss_probability:
            seen_cve_ids[item.cve_id] = item
    unique_items = list(seen_cve_ids.values())
    top_epss = sorted(unique_items, key=lambda x: x.epss_probability, reverse=True)[:5]
    top_priorities = sorted(
        (item for item in unique_items if item.has_priority and not item.has_risk_acceptance),
        key=lambda x: (
            x.priority_deadline is None,
            x.priority_deadline or x.first_seen or datetime.max,
            -x.severity.value,
            -x.epss_probability,
        ),
    )[:8]

    # "Fix first" ranking for ops teams. Uses the global floor even when this view ignores it.
    fix_first_min_cvss, fix_first_min_epss = resolve_view_thresholds(current_user, settings, ignore_thresholds=False)
    fix_first, fix_first_excluded = select_fix_first(unique_items, fix_first_min_cvss, fix_first_min_epss, always_show)

    return DashboardData(
        stat_total_cves=total,
        stat_escalations=escalations,
        stat_upcoming_escalations=len(upcoming_escalations),
        stat_fixable_critical_cves=fixable_critical,
        stat_open_risk_acceptances=open_ra,
        stat_fix_overdue_cves=fix_overdue,
        stat_in_remediation=stat_in_remediation,
        stat_kev_cves=stat_kev_cves,
        stat_ransomware_cves=stat_ransomware_cves,
        fix_overdue_threshold_days=fix_overdue_threshold_days,
        severity_distribution=[
            SeverityCount(severity=SeverityLevel(r["severity"]), count=r["count"]) for r in sev_dist
        ],
        cves_per_namespace=[
            NamespaceCveCount(
                namespace=r["namespace"],
                count=r["count"],
                critical=r.get("critical", 0),
                important=r.get("important", 0),
                moderate=r.get("moderate", 0),
                low=r.get("low", 0),
                unknown=r.get("unknown", 0),
                cluster_count=r.get("cluster_count", 1),
            )
            for r in ns_counts
        ],
        priority_cves=top_priorities,
        high_epss_cves=top_epss,
        cve_trend=[
            CveTrendPoint(
                date=r["date"],
                critical=r.get("critical", 0),
                important=r.get("important", 0),
                moderate=r.get("moderate", 0),
                low=r.get("low", 0),
            )
            for r in bucket_trend_weekly(trend, datetime.now(UTC).date())
        ],
        epss_matrix=epss_matrix,
        cluster_heatmap=cluster_heatmap,
        aging_distribution=aging_distribution,
        risk_acceptance_pipeline=risk_acceptance_pipeline,
        fixability_breakdown=FixabilityCount(**fixability_data),
        cve_history=cve_history_data,
        mttr_by_severity=mttr_data,
        fix_first_cves=fix_first,
        fix_first_excluded=fix_first_excluded,
    )
