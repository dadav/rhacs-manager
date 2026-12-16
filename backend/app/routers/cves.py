import logging
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response
from sqlalchemy import or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..auth.middleware import CurrentUser, get_current_user, require_sec_team
from ..config import settings as app_settings
from ..deps import get_app_db, get_stackrox_db
from ..i18n import ApiError, get_language
from ..mail import service as mail_svc
from ..models.cve_comment import CveComment
from ..models.cve_priority import CvePriority
from ..models.escalation import Escalation
from ..models.global_settings import GlobalSettings
from ..models.namespace_contact import NamespaceContact
from ..models.remediation import Remediation
from ..models.risk_acceptance import RiskAcceptance, RiskStatus
from ..models.suppression_rule import SuppressionRule, SuppressionStatus, SuppressionType
from ..schemas.common import PaginatedResponse
from ..schemas.cve import (
    AffectedComponent,
    AffectedDeployment,
    ComponentPlacement,
    ContactLocation,
    CveCommentCreate,
    CveCommentResponse,
    CveCommentUpdate,
    CveDetail,
    CveListItem,
    CveOriginRating,
    CveRiskAcceptanceSummary,
    ImageCveDetail,
    ImageCveGroup,
    SeverityLevel,
    VulnOrigin,
)
from ..schemas.cve_alias import CveAliasesResponse, CveAliasesUpdate
from ..schemas.fix_rollup import FixRollupResponse
from ..schemas.impact_analysis import ImpactAnalysisPreview, ImpactAnalysisRequest, ImpactAnalysisResult
from ..services import comment_service, llm_service
from ..services import responsibility_service as rsp
from ..services.audit_service import log_action
from ..services.comment_content import enrich_segments
from ..services.cve_access import has_visible_remediation, user_can_access_cve
from ..services.cve_alias_service import enrich_aliases, load_aliases, matching_alias_cve_ids, replace_aliases
from ..services.cve_filter_service import (
    fetch_filtered_cve_page,
    fetch_filtered_cves,
    is_location_suppressed,
    require_threat_signals,
    resolve_view_thresholds,
    threshold_bypass_ids,
)
from ..services.escalation_rules import escalation_locations, level_deadlines, pick_matching_rule
from ..services.fix_rollup_service import build_fix_rollup
from ..services.image_groups import get_cached_image_groups
from ..services.impact_analysis_service import ImpactContext, build_impact_context
from ..services.risk_acceptance_service import deployment_covered_by_scope, normalize_scope, user_can_access_ra
from ..services.ui_requests import is_ui_request
from ..stackrox import queries as sx
from ..stackrox.decoder import decode_cve_protobuf
from ..stackrox.vuln_origin import origin_name, origin_names
from ._scope import narrow_namespaces

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/cves", tags=["cves"])


async def _get_settings(db: AsyncSession) -> GlobalSettings | None:
    r = await db.execute(select(GlobalSettings).limit(1))
    return r.scalar_one_or_none()


def _origin_or_none(code: int | None) -> VulnOrigin | None:
    name = origin_name(code)
    return VulnOrigin(name) if name else None


async def _visible_detail_pairs(
    current_user: CurrentUser,
    sx_db: AsyncSession,
    cluster: str | None,
    namespace: str | None,
) -> list[tuple[str, str]]:
    """(namespace, cluster) pairs a CVE detail request may read.

    Starts from the user's visibility (all StackRox namespaces for sec team and
    wildcard users, otherwise ``current_user.namespaces``) and narrows it to the
    sidebar scope. Narrowing never widens: an out-of-scope filter yields ``[]``.
    """
    if current_user.can_see_all_namespaces:
        all_ns = await sx.list_namespaces(sx_db)
        pairs = [(r["namespace"], r["cluster_name"]) for r in all_ns]
    else:
        pairs = list(current_user.namespaces)
    return narrow_namespaces(pairs, cluster, namespace)


def _contact_email_locations(
    pairs: list[tuple[str, str]],
    contacts: list[NamespaceContact],
    default_email: str,
) -> dict[str, list[ContactLocation]]:
    """Map each contact email to the affected (namespace, cluster) pairs it covers.

    An explicit contact row covers its exact pair, even with an empty email (then it
    contributes no address but still blocks the default). The default email covers
    only pairs without a row. Emails are sorted, pairs by cluster then namespace.
    """
    pair_set = set(pairs)
    pairs_by_email: dict[str, set[tuple[str, str]]] = {}
    covered_pairs: set[tuple[str, str]] = set()
    for contact in contacts:
        pair = (contact.namespace, contact.cluster_name)
        if pair not in pair_set:
            continue
        covered_pairs.add(pair)
        if contact.escalation_email:
            pairs_by_email.setdefault(contact.escalation_email, set()).add(pair)
    uncovered = pair_set - covered_pairs
    if uncovered and default_email:
        pairs_by_email.setdefault(default_email, set()).update(uncovered)
    return {
        email: [
            ContactLocation(cluster_name=cluster_name, namespace=namespace)
            for namespace, cluster_name in sorted(pairs_by_email[email], key=lambda p: (p[1], p[0]))
        ]
        for email in sorted(pairs_by_email)
    }


@router.get("", response_model=PaginatedResponse[CveListItem])
async def list_cves(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    search: str | None = Query(None),
    severity: int | None = Query(None),
    fixable: bool | None = Query(None),
    prioritized_only: bool = Query(False),
    sort_by: str = Query("severity"),
    sort_desc: bool = Query(True),
    cvss_min: float | None = Query(None, ge=0, le=10),
    epss_min: float | None = Query(None, ge=0, le=1),
    component: str | None = Query(None),
    origin: VulnOrigin | None = Query(None),
    risk_status: str | None = Query(None),
    cluster: str | None = Query(None),
    namespace: str | None = Query(None),
    age_min: int | None = Query(None, ge=0),
    age_max: int | None = Query(None, ge=0),
    deployment: str | None = Query(None),
    show_suppressed: bool = Query(False),
    remediation_status: str | None = Query(None),
    show_remediated: bool = Query(False),
    fix_overdue: bool = Query(False),
    deployment_id: str | None = Query(None),
    ignore_thresholds: bool = Query(False),
    subscribed_only: bool = Query(False),
    kev_only: bool = Query(False),
    ransomware_only: bool = Query(False),
    current_user: CurrentUser = Depends(get_current_user),
    app_db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
    use_ui_snapshot: bool = Depends(is_ui_request),
) -> PaginatedResponse[CveListItem]:
    items, total = await fetch_filtered_cve_page(
        current_user,
        app_db,
        sx_db,
        page=page,
        page_size=page_size,
        use_ui_snapshot=use_ui_snapshot is True,
        search=search,
        severity=severity,
        fixable=fixable,
        prioritized_only=prioritized_only,
        sort_by=sort_by,
        sort_desc=sort_desc,
        cvss_min=cvss_min,
        epss_min=epss_min,
        component=component,
        risk_status=risk_status,
        cluster=cluster,
        namespace=namespace,
        age_min=age_min,
        age_max=age_max,
        deployment=deployment,
        show_suppressed=show_suppressed,
        remediation_status=remediation_status,
        show_remediated=show_remediated,
        fix_overdue=fix_overdue,
        deployment_id=deployment_id,
        ignore_thresholds=ignore_thresholds,
        origin=origin,
        subscribed_only=subscribed_only,
        include_kev=True,
        kev_only=kev_only,
        ransomware_only=ransomware_only,
    )

    return PaginatedResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/fixes", response_model=FixRollupResponse)
async def list_component_fixes(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    sort_by: str = Query("fixable_cves"),
    sort_desc: bool = Query(True),
    fixable_only: bool = Query(False),
    image_id: str | None = Query(None),
    search: str | None = Query(None),
    severity: int | None = Query(None),
    fixable: bool | None = Query(None),
    prioritized_only: bool = Query(False),
    cvss_min: float | None = Query(None, ge=0, le=10),
    epss_min: float | None = Query(None, ge=0, le=1),
    component: str | None = Query(None),
    origin: VulnOrigin | None = Query(None),
    risk_status: str | None = Query(None),
    cluster: str | None = Query(None),
    namespace: str | None = Query(None),
    age_min: int | None = Query(None, ge=0),
    age_max: int | None = Query(None, ge=0),
    deployment: str | None = Query(None),
    show_suppressed: bool = Query(False),
    remediation_status: str | None = Query(None),
    show_remediated: bool = Query(False),
    fix_overdue: bool = Query(False),
    deployment_id: str | None = Query(None),
    ignore_thresholds: bool = Query(False),
    subscribed_only: bool = Query(False),
    kev_only: bool = Query(False),
    ransomware_only: bool = Query(False),
    current_user: CurrentUser = Depends(get_current_user),
    app_db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
    use_ui_snapshot: bool = Depends(is_ui_request),
) -> FixRollupResponse:
    """CVEs grouped by installed component version, with the version that fixes them.

    Takes the same filters as ``GET /cves`` so both views show the same CVE set.
    """
    return await build_fix_rollup(
        current_user,
        app_db,
        sx_db,
        page=page,
        page_size=page_size,
        sort_by=sort_by,
        sort_desc=sort_desc,
        image_id=image_id,
        fixable_only=fixable_only,
        use_ui_snapshot=use_ui_snapshot is True,
        filters={
            "search": search,
            "severity": severity,
            "fixable": fixable,
            "prioritized_only": prioritized_only,
            "cvss_min": cvss_min,
            "epss_min": epss_min,
            "component": component,
            "risk_status": risk_status,
            "cluster": cluster,
            "namespace": namespace,
            "age_min": age_min,
            "age_max": age_max,
            "deployment": deployment,
            "show_suppressed": show_suppressed,
            "remediation_status": remediation_status,
            "show_remediated": show_remediated,
            "fix_overdue": fix_overdue,
            "deployment_id": deployment_id,
            "ignore_thresholds": ignore_thresholds,
            "origin": origin,
            "subscribed_only": subscribed_only,
            "include_kev": True,
            "kev_only": kev_only,
            "ransomware_only": ransomware_only,
        },
    )


@router.get("/by-image", response_model=list[ImageCveGroup])
async def list_cves_by_image(
    cluster: str | None = Query(None),
    namespace: str | None = Query(None),
    search: str | None = Query(None),
    severity: int | None = Query(None),
    fixable: bool | None = Query(None),
    cvss_min: float | None = Query(None, ge=0, le=10),
    epss_min: float | None = Query(None, ge=0, le=1),
    component: str | None = Query(None),
    origin: VulnOrigin | None = Query(None),
    image_name: str | None = Query(None),
    ignore_thresholds: bool = Query(False),
    kev_only: bool = Query(False),
    ransomware_only: bool = Query(False),
    current_user: CurrentUser = Depends(get_current_user),
    app_db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
    use_ui_snapshot: bool = Depends(is_ui_request),
) -> list[ImageCveGroup]:
    """Group CVEs by container image to show which images have the most CVEs.

    Membership comes from the canonical /cves set of the same scope, including
    thresholds, suppression, remediation, and threat-signal filters.
    """
    signals = await require_threat_signals()
    settings = await _get_settings(app_db)
    min_cvss, min_epss = resolve_view_thresholds(current_user, settings, ignore_thresholds)

    from ._scope import narrow_namespaces

    has_scope = cluster is not None or namespace is not None
    if current_user.can_see_all_namespaces:
        if has_scope:
            all_ns = await sx.list_namespaces(sx_db)
            namespaces_list: list[tuple[str, str]] | None = narrow_namespaces(
                [(r["namespace"], r["cluster_name"]) for r in all_ns],
                cluster,
                namespace,
            )
        else:
            namespaces_list = None
    else:
        if not current_user.has_namespaces:
            return []
        namespaces_list = narrow_namespaces(current_user.namespaces, cluster, namespace)

    prio_result = await app_db.execute(select(CvePriority.cve_id))
    always_show: set[str] = {row[0] for row in prio_result}
    ra_result = await app_db.execute(
        select(RiskAcceptance.cve_id).where(
            RiskAcceptance.status.in_([RiskStatus.requested, RiskStatus.approved]),
        )
    )
    always_show = threshold_bypass_ids(always_show, {row[0] for row in ra_result})

    use_image_snapshot = (
        use_ui_snapshot is True
        and namespaces_list is None
        and not any((search, component, image_name, origin, kev_only, ransomware_only, ignore_thresholds))
        and cvss_min is None
        and epss_min is None
        and severity is None
        and fixable is None
    )
    candidates = await fetch_filtered_cves(
        current_user,
        app_db,
        sx_db,
        cluster=cluster,
        namespace=namespace,
        ignore_thresholds=ignore_thresholds,
        include_kev=True,
        kev_only=kev_only,
        ransomware_only=ransomware_only,
        threat_signals=signals,
        include_component_names=False,
        **({"use_ui_snapshot": True} if use_image_snapshot else {}),
    )
    if not candidates:
        return []

    rows = (
        await get_cached_image_groups({c.cve_id for c in candidates}, min_cvss, min_epss, always_show)
        if use_image_snapshot
        else None
    )
    if rows is None:
        rows = await sx.get_cves_grouped_by_image(
            sx_db,
            namespaces_list,
            min_cvss,
            min_epss,
            always_show,
            search=search,
            alias_cve_ids=await matching_alias_cve_ids(app_db, search),
            severity=severity,
            fixable=fixable,
            cvss_min=cvss_min,
            epss_min=epss_min,
            component=component,
            image_name=image_name,
            origin=origin.value if origin else None,
            allowed_cve_ids=[c.cve_id for c in candidates],
        )
    return [
        ImageCveGroup(
            image_name=r["image_name"] or "unknown",
            image_id=r["image_id"] or "",
            total_cves=r["total_cves"],
            critical_cves=r["critical_cves"],
            high_cves=r["high_cves"],
            medium_cves=r["medium_cves"],
            low_cves=r["low_cves"],
            max_cvss=float(r["max_cvss"]),
            max_epss=float(r["max_epss"]),
            fixable_cves=r["fixable_cves"],
            affected_deployments=r["affected_deployments"],
            namespaces=list(r["namespaces"]) if r["namespaces"] else [],
            clusters=list(r["clusters"]) if r["clusters"] else [],
        )
        for r in rows
    ]


@router.get("/by-image/{image_id:path}/cves", response_model=list[ImageCveDetail])
async def list_cves_for_image(
    image_id: str,
    cluster: str | None = Query(None),
    namespace: str | None = Query(None),
    search: str | None = Query(None),
    severity: int | None = Query(None),
    fixable: bool | None = Query(None),
    cvss_min: float | None = Query(None),
    epss_min: float | None = Query(None),
    component: str | None = Query(None),
    origin: VulnOrigin | None = Query(None),
    ignore_thresholds: bool = Query(False),
    kev_only: bool = Query(False),
    ransomware_only: bool = Query(False),
    current_user: CurrentUser = Depends(get_current_user),
    app_db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> list[ImageCveDetail]:
    """Get all visible CVEs for a specific image.

    Membership comes from the canonical /cves set restricted to the namespaces
    running this image; per-image filters and counts stay in SQL.
    """
    signals = await require_threat_signals()
    settings = await _get_settings(app_db)
    min_cvss, min_epss = resolve_view_thresholds(current_user, settings, ignore_thresholds)

    from ._scope import narrow_namespaces

    has_scope = cluster is not None or namespace is not None
    if current_user.can_see_all_namespaces:
        if has_scope:
            all_ns = await sx.list_namespaces(sx_db)
            namespaces_list: list[tuple[str, str]] | None = narrow_namespaces(
                [(r["namespace"], r["cluster_name"]) for r in all_ns],
                cluster,
                namespace,
            )
        else:
            namespaces_list = None
    else:
        if not current_user.has_namespaces:
            return []
        namespaces_list = narrow_namespaces(current_user.namespaces, cluster, namespace)

    prio_result = await app_db.execute(select(CvePriority.cve_id))
    always_show: set[str] = {row[0] for row in prio_result}
    ra_result = await app_db.execute(
        select(RiskAcceptance.cve_id).where(
            RiskAcceptance.status.in_([RiskStatus.requested, RiskStatus.approved]),
        )
    )
    always_show = threshold_bypass_ids(always_show, {row[0] for row in ra_result})

    image_namespaces = await sx.get_image_namespaces(sx_db, image_id)
    if not image_namespaces:
        return []
    candidates = await fetch_filtered_cves(
        current_user,
        app_db,
        sx_db,
        cluster=cluster,
        namespace=namespace,
        restrict_namespaces=image_namespaces,
        ignore_thresholds=ignore_thresholds,
        include_kev=True,
        kev_only=kev_only,
        ransomware_only=ransomware_only,
        threat_signals=signals,
        include_component_names=False,
    )
    if not candidates:
        return []

    rows = await sx.get_cves_for_image(
        sx_db,
        image_id,
        namespaces_list,
        min_cvss,
        min_epss,
        always_show,
        search=search,
        alias_cve_ids=await matching_alias_cve_ids(app_db, search),
        severity=severity,
        fixable=fixable,
        filter_cvss_min=cvss_min,
        filter_epss_min=epss_min,
        component=component,
        origin=origin.value if origin else None,
        allowed_cve_ids=[c.cve_id for c in candidates],
    )
    items = [
        ImageCveDetail(
            cve_id=r["cve_id"],
            severity=SeverityLevel(r["severity"]),
            cvss=float(r["cvss"]),
            epss_probability=float(r["epss_probability"]),
            impact_score=float(r["impact_score"]),
            fixable=bool(r["fixable"]),
            fixed_by=r.get("fixed_by"),
            affected_deployments=int(r["affected_deployments"]),
            first_seen=r.get("first_seen"),
            published_on=r.get("published_on"),
            fix_available_since=r.get("fix_available_since"),
            is_kev=signals.get(r["cve_id"]).is_kev,
            known_ransomware_campaign=signals.get(r["cve_id"]).known_ransomware_campaign,
        )
        for r in rows
    ]

    await enrich_aliases(app_db, items)
    return items


@router.get("/{cve_id}", response_model=CveDetail)
async def get_cve(
    cve_id: str,
    cluster: str | None = Query(None),
    namespace: str | None = Query(None),
    current_user: CurrentUser = Depends(get_current_user),
    app_db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> CveDetail:
    # Every StackRox read below uses these pairs, so the detail never shows data
    # outside the user's visibility or the selected sidebar scope.
    has_scope = cluster is not None or namespace is not None
    ns = await _visible_detail_pairs(current_user, sx_db, cluster, namespace)
    cve_data = await sx.get_cve_detail(sx_db, cve_id, ns) if ns else None

    # A CVE that no longer affects the visible scope stays reachable while the user
    # can see a remediation for it (revisit after the fix). Only CVE-level facts are
    # read org-wide then; every location-scoped read is skipped.
    no_longer_affected = False
    if not cve_data:
        if not await has_visible_remediation(app_db, current_user, cve_id, cluster, namespace):
            # Truthiness mirrors narrow_namespaces: empty params do not narrow.
            raise ApiError(404, "cve_not_found_in_scope" if cluster or namespace else "cve_not_found")
        no_longer_affected = True
        cve_data = await sx.get_cve_facts(sx_db, cve_id) or {"cve_id": cve_id}
    # Access is settled above; only now read the (scope-independent) threat signals.
    signal = (await require_threat_signals()).get(cve_id)
    # Workflow records (risk acceptances, escalations) are limited to what the user may see.
    restrict_workflow = not current_user.can_see_all_namespaces

    prio_result = await app_db.execute(
        select(CvePriority).options(selectinload(CvePriority.setter)).where(CvePriority.cve_id == cve_id)
    )
    priority = prio_result.scalar_one_or_none()

    ra_query = (
        select(RiskAcceptance)
        .options(selectinload(RiskAcceptance.creator))
        .where(
            RiskAcceptance.cve_id == cve_id,
            RiskAcceptance.status.in_([RiskStatus.requested, RiskStatus.approved]),
        )
        .order_by(
            # Prefer approved over requested, then most recent
            RiskAcceptance.status.asc(),
            RiskAcceptance.created_at.desc(),
        )
    )
    ra_result = await app_db.execute(ra_query)
    active_acceptances = list(ra_result.scalars().all())
    escalation_risk_accepted = any(a.status == RiskStatus.approved for a in active_acceptances)
    if restrict_workflow:
        active_acceptances = [a for a in active_acceptances if user_can_access_ra(current_user, a)]
    # Ordered approved-first, then most recent (see ra_query), so the first row
    # is the one surfaced as the CVE-level status.
    acceptance = active_acceptances[0] if active_acceptances else None

    esc_result = await app_db.execute(select(Escalation).where(Escalation.cve_id == cve_id))
    escalations = list(esc_result.scalars().all())
    if restrict_workflow:
        visible_pairs = set(narrow_namespaces(list(current_user.namespaces), cluster, namespace))
        escalations = [e for e in escalations if (e.namespace, e.cluster_name) in visible_pairs]
    esc_dates: dict[int, datetime | None] = {1: None, 2: None, 3: None}
    for esc in escalations:
        cur = esc_dates.get(esc.level)
        if cur is None or esc.triggered_at < cur:
            esc_dates[esc.level] = esc.triggered_at

    first_system_occurrence: datetime | None = None
    if current_user.can_see_all_namespaces:
        # System-wide fact, independent of the sidebar scope.
        first_system_occurrence = await sx.get_first_system_occurrence(sx_db, cve_id)

    esc_expected: dict[int, datetime | None] = {1: None, 2: None, 3: None}
    rule = None
    first_seen = cve_data.get("first_seen")
    fix_available_since = cve_data.get("fix_available_since")
    if first_seen or fix_available_since:
        settings = await _get_settings(app_db)
        if settings and settings.escalation_rules:
            severity = cve_data.get("severity", 0)
            epss = float(cve_data.get("epss_probability", 0))
            # Strictest matching rule only — must mirror the scheduler's escalation check.
            rule = pick_matching_rule(settings.escalation_rules, severity, epss)
            if rule is not None:
                deadlines = level_deadlines(
                    rule,
                    first_seen=first_seen,
                    fix_available_since=fix_available_since,
                )
                for lvl, dt in deadlines.items():
                    esc_expected[lvl] = dt

    # Fetch protobuf data for summary, references, and advisory. This is public
    # CVE text, so a no-longer-affected detail may read it from any row.
    if no_longer_affected or (current_user.can_see_all_namespaces and not has_scope):
        proto_row = await sx.get_cve_protobuf_data_all(sx_db, cve_id)
    else:
        proto_row = await sx.get_cve_protobuf_data(sx_db, cve_id, ns)

    proto_data: dict = {"summary": None, "link": None, "references": [], "cvss_metric_urls": []}
    advisory_name: str | None = None
    advisory_link: str | None = None
    if proto_row:
        if proto_row.get("serialized"):
            proto_data = decode_cve_protobuf(proto_row["serialized"])
        advisory_name = proto_row.get("advisory_name") or None
        advisory_link = proto_row.get("advisory_link") or None

    deployments: list[dict] = []
    components: list[dict] = []
    component_placements: list[dict] = []
    origin_ratings: list[dict] = []
    if not no_longer_affected:
        deployments = await sx.get_affected_deployments(sx_db, cve_id, ns)
        components = await sx.get_affected_components_with_origin(sx_db, cve_id, ns)
        component_placements = await sx.get_cve_component_placements(sx_db, cve_id, ns)
        origin_ratings = await sx.get_cve_origin_ratings(sx_db, cve_id, ns)
    contact_email_locations: dict[str, list[ContactLocation]] = {}
    if current_user.can_see_all_namespaces and deployments:
        # Deployments are already narrowed to the sidebar scope; suppressed ones still count.
        ns_cluster_pairs = sorted(
            {(d["namespace"], d["cluster_name"]) for d in deployments if d.get("namespace") and d.get("cluster_name")}
        )
        if ns_cluster_pairs:
            contact_result = await app_db.execute(
                select(NamespaceContact).where(
                    tuple_(
                        NamespaceContact.namespace,
                        NamespaceContact.cluster_name,
                    ).in_(ns_cluster_pairs)
                )
            )
            contact_email_locations = _contact_email_locations(
                ns_cluster_pairs,
                list(contact_result.scalars().all()),
                app_settings.default_escalation_email,
            )
    contact_emails = list(contact_email_locations)

    # Per-deployment coverage: a CVE-level risk acceptance / remediation /
    # false-positive may only apply to a subset of the affected deployments.
    # Matching against the (already visibility-filtered) deployment list keeps
    # the annotations scoped to what the user is allowed to see.
    approved_scopes = [a.scope for a in active_acceptances if a.status == RiskStatus.approved]
    requested_scopes = [a.scope for a in active_acceptances if a.status == RiskStatus.requested]

    rem_result = await app_db.execute(select(Remediation).where(Remediation.cve_id == cve_id))
    remediation_status_by_target: dict[tuple[str, str, str], str] = {
        (r.namespace, r.cluster_name, r.responsibility_key): r.status.value for r in rem_result.scalars().all()
    }
    # Per deployment image: namespace team or confirmed platform rule (ADR 0013).
    rule_index = await rsp.load_rule_index(app_db)

    def _responsibility_for(d: dict) -> dict:
        if rule_index is None:
            return {"responsibility": rsp.LABEL_UNKNOWN, "responsibility_key": None, "remediation_status": None}
        key = rule_index.key_for(d["cluster_name"], d["namespace"], d.get("deployment_id"), d.get("image_name"))
        return {
            **rsp.target_label(rule_index, key),
            "responsibility_key": key,
            "remediation_status": remediation_status_by_target.get((d["namespace"], d["cluster_name"], key)),
        }

    deployment_responsibility = [_responsibility_for(d) for d in deployments]
    if rule_index is None:
        cve_responsibility = rsp.LABEL_UNKNOWN
    else:
        cve_responsibility = (
            rsp.label_for_keys({r["responsibility_key"] for r in deployment_responsibility}) or rsp.LABEL_NAMESPACE
        )

    sup_result = await app_db.execute(
        select(SuppressionRule).where(
            or_(SuppressionRule.type == SuppressionType.component, SuppressionRule.cve_id == cve_id),
            SuppressionRule.status == SuppressionStatus.approved,
        )
    )
    suppression_rules = list(sup_result.scalars().all())
    cve_rules = [s for s in suppression_rules if s.type == SuppressionType.cve]
    component_rules = [s for s in suppression_rules if s.type == SuppressionType.component]
    components_by_pair: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for deployment in deployments:
        pair = (deployment["namespace"], deployment["cluster_name"])
        components_by_pair.setdefault(pair, set()).update(
            (p["component_name"], p["component_version"])
            for p in component_placements
            if p["image_id"] == deployment["image_id"]
        )
    suppressed_pairs = {
        pair
        for pair, components_at_pair in components_by_pair.items()
        if is_location_suppressed(cve_id, *pair, list(components_at_pair), cve_rules, component_rules)
    }
    deployments = [{**d, "is_suppressed": (d["namespace"], d["cluster_name"]) in suppressed_pairs} for d in deployments]

    def _ra_status_for(deployment: dict) -> str | None:
        if any(deployment_covered_by_scope(scope, deployment) for scope in approved_scopes):
            return RiskStatus.approved.value
        if any(deployment_covered_by_scope(scope, deployment) for scope in requested_scopes):
            return RiskStatus.requested.value
        return None

    aliases = await load_aliases(app_db, [cve_id])
    return CveDetail(
        aliases=aliases.get(cve_id, []),
        cve_id=cve_data["cve_id"],
        severity=SeverityLevel(cve_data.get("severity", 0)),
        cvss=float(cve_data.get("cvss", 0)),
        epss_probability=float(cve_data.get("epss_probability", 0)),
        impact_score=float(cve_data.get("impact_score", 0)),
        fixable=bool(cve_data.get("fixable", False)),
        fixed_by=cve_data.get("fixed_by"),
        affected_images=int(cve_data.get("affected_images", 0)),
        affected_deployments=int(cve_data.get("affected_deployments", 0)),
        first_seen=cve_data.get("first_seen"),
        published_on=cve_data.get("published_on"),
        fix_available_since=cve_data.get("fix_available_since"),
        first_system_occurrence=first_system_occurrence,
        impact_analysis_enabled=app_settings.llm_enabled,
        operating_system=cve_data.get("operating_system"),
        origins=[VulnOrigin(name) for name in origin_names(cve_data.get("origin_codes"))],
        component_placements=[ComponentPlacement(**p) for p in component_placements],
        escalation_locations=escalation_locations(
            deployments,
            [
                {
                    "cluster_name": e.cluster_name,
                    "namespace": e.namespace,
                    "level": e.level,
                    "triggered_at": e.triggered_at,
                }
                for e in escalations
            ],
            rule,
            fix_available_since=fix_available_since,
            risk_accepted=escalation_risk_accepted,
        ),
        origin_ratings=[
            CveOriginRating(
                origin=_origin_or_none(r["origin_code"]),
                severity=SeverityLevel(r["severity"] or 0),
                cvss=float(r["cvss"] or 0),
                components=int(r["components"]),
            )
            for r in origin_ratings
        ],
        summary=proto_data.get("summary"),
        link=proto_data.get("link"),
        references=proto_data.get("references", []),
        cvss_metric_urls=proto_data.get("cvss_metric_urls", []),
        advisory_name=advisory_name,
        advisory_link=advisory_link,
        has_priority=priority is not None,
        priority_level=priority.priority.value if priority else None,
        priority_reason=priority.reason if priority else None,
        priority_set_by_name=priority.setter.display_name if priority else None,
        priority_deadline=priority.deadline if priority else None,
        has_risk_acceptance=acceptance is not None,
        risk_acceptance_status=acceptance.status.value if acceptance else None,
        risk_acceptance_id=str(acceptance.id) if acceptance else None,
        priority_created_at=priority.created_at if priority else None,
        risk_acceptance_requested_at=acceptance.created_at if acceptance else None,
        risk_acceptance_reviewed_at=acceptance.reviewed_at if acceptance else None,
        active_risk_acceptances=[
            CveRiskAcceptanceSummary(
                id=str(a.id),
                status=a.status.value,
                created_by=a.created_by,
                created_by_name=a.creator.display_name if a.creator else a.created_by,
                scope=normalize_scope(a.scope),
            )
            for a in active_acceptances
        ],
        escalation_level1_at=esc_dates[1],
        escalation_level2_at=esc_dates[2],
        escalation_level3_at=esc_dates[3],
        escalation_level1_expected=esc_expected[1],
        escalation_level2_expected=esc_expected[2],
        escalation_level3_expected=esc_expected[3],
        contact_emails=contact_emails,
        contact_email_locations=contact_email_locations,
        no_longer_affected=no_longer_affected,
        responsibility=cve_responsibility,
        is_kev=signal.is_kev,
        known_ransomware_campaign=signal.known_ransomware_campaign,
        affected_deployments_list=[
            AffectedDeployment(
                deployment_id=str(d["deployment_id"]),
                deployment_name=d["deployment_name"],
                namespace=d["namespace"],
                cluster_name=d["cluster_name"],
                image_name=d.get("image_name", ""),
                image_id=d.get("image_id", ""),
                first_seen=d.get("first_seen"),
                risk_acceptance_status=_ra_status_for(d),
                is_suppressed=d["is_suppressed"],
                **responsibility,
            )
            for d, responsibility in zip(deployments, deployment_responsibility, strict=True)
        ],
        components=[
            AffectedComponent(
                component_name=c["component_name"],
                component_version=c["component_version"],
                fixable=bool(c.get("fixable", False)),
                fixed_by=c.get("fixed_by"),
                origin=_origin_or_none(c.get("origin_code")),
            )
            for c in components
        ],
    )


async def _require_cve_access(
    cve_id: str,
    current_user: CurrentUser,
    app_db: AsyncSession,
    sx_db: AsyncSession,
) -> None:
    """Comments are readable and writable only for CVEs the caller may open."""
    if not await user_can_access_cve(app_db, sx_db, current_user, cve_id):
        raise ApiError(404, "cve_not_found")


@router.get("/{cve_id}/comments", response_model=list[CveCommentResponse])
async def list_cve_comments(
    cve_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    app_db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> list[CveCommentResponse]:
    await _require_cve_access(cve_id, current_user, app_db, sx_db)
    result = await app_db.execute(select(CveComment).where(CveComment.cve_id == cve_id).order_by(CveComment.created_at))
    comments = result.scalars().all()

    # Sec-team users see the escalation context label on scoped comments.
    # Regular users always get null context.
    esc_map: dict[UUID, Escalation] = {}
    if current_user.is_sec_team:
        esc_ids = {c.escalation_id for c in comments if c.escalation_id is not None}
        if esc_ids:
            esc_result = await app_db.execute(select(Escalation).where(Escalation.id.in_(esc_ids)))
            esc_map = {e.id: e for e in esc_result.scalars().all()}

    users = await comment_service.load_comment_users(app_db, comments)
    display_by_id = comment_service.display_map(users)

    out = []
    for c in comments:
        user = users.get(c.user_id)
        out.append(
            CveCommentResponse(
                id=c.id,
                cve_id=c.cve_id,
                user_id=c.user_id,
                username=user.username if user else c.user_id,
                display_name=user.display_name if user else c.user_id,
                message=c.message,
                content=enrich_segments(c.content_segments, display_by_id),
                created_at=c.created_at,
                updated_at=c.updated_at,
                is_sec_team=user.role.value == "sec_team" if user else False,
                escalation_context=comment_service.escalation_context(esc_map.get(c.escalation_id))
                if c.escalation_id
                else None,
            )
        )
    return out


@router.post("/{cve_id}/comments", response_model=CveCommentResponse, status_code=201)
async def add_cve_comment(
    cve_id: str,
    body: CveCommentCreate,
    background_tasks: BackgroundTasks,
    current_user: CurrentUser = Depends(get_current_user),
    app_db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> CveCommentResponse:
    await _require_cve_access(cve_id, current_user, app_db, sx_db)
    response, email_jobs = await comment_service.add_cve_comment(
        app_db,
        cve_id=cve_id,
        message=body.message,
        content=body.content,
        current_user=current_user,
        sx_db=sx_db,
    )
    if email_jobs:
        background_tasks.add_task(mail_svc.send_mention_emails, email_jobs)
    return response


@router.patch("/{cve_id}/comments/{comment_id}", response_model=CveCommentResponse)
async def update_cve_comment(
    cve_id: str,
    comment_id: UUID,
    body: CveCommentUpdate,
    background_tasks: BackgroundTasks,
    current_user: CurrentUser = Depends(get_current_user),
    app_db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> CveCommentResponse:
    await _require_cve_access(cve_id, current_user, app_db, sx_db)
    response, email_jobs = await comment_service.update_cve_comment(
        app_db,
        cve_id=cve_id,
        comment_id=comment_id,
        message=body.message,
        content=body.content,
        current_user=current_user,
    )
    if email_jobs:
        background_tasks.add_task(mail_svc.send_mention_emails, email_jobs)
    return response


@router.delete("/{cve_id}/comments/{comment_id}", status_code=204)
async def delete_cve_comment(
    cve_id: str,
    comment_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    app_db: AsyncSession = Depends(get_app_db),
) -> Response:
    result = await app_db.execute(select(CveComment).where(CveComment.id == comment_id, CveComment.cve_id == cve_id))
    comment = result.scalar_one_or_none()
    if not comment:
        raise ApiError(404, "comment_not_found")
    if comment.user_id != current_user.id:
        raise ApiError(403, "comment_delete_forbidden")

    # Deleting the last comment linked to an escalation returns its workspace row
    # to "needs action". Record a text-free audit entry for the removal.
    if comment.escalation_id is not None:
        esc_result = await app_db.execute(select(Escalation).where(Escalation.id == comment.escalation_id))
        esc = esc_result.scalar_one_or_none()
        await log_action(
            app_db,
            current_user.id,
            "escalation_comment_deleted",
            "escalation",
            str(comment.escalation_id),
            details={
                "cve_id": comment.cve_id,
                "comment_id": str(comment.id),
                "cluster_name": esc.cluster_name if esc else None,
                "namespace": esc.namespace if esc else None,
                "level": esc.level if esc else None,
            },
        )

    await app_db.delete(comment)
    await app_db.commit()
    return Response(status_code=204)


@router.get("/{cve_id}/deployments", response_model=list[AffectedDeployment])
async def get_cve_deployments(
    cve_id: str,
    cluster: str | None = Query(None),
    namespace: str | None = Query(None),
    current_user: CurrentUser = Depends(get_current_user),
    app_db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> list[AffectedDeployment]:
    ns = await _visible_detail_pairs(current_user, sx_db, cluster, namespace)
    if not ns:
        return []

    deployments = await sx.get_affected_deployments(sx_db, cve_id, ns)
    return [
        AffectedDeployment(
            deployment_id=str(d["deployment_id"]),
            deployment_name=d["deployment_name"],
            namespace=d["namespace"],
            cluster_name=d["cluster_name"],
            image_name=d.get("image_name", ""),
            first_seen=d.get("first_seen"),
        )
        for d in deployments
    ]


async def _impact_context(
    cve_id: str,
    deployment_id: UUID,
    cluster: str | None,
    namespace: str | None,
    current_user: CurrentUser,
    sx_db: AsyncSession,
) -> ImpactContext:
    """Findings of one deployment, rechecked against current access, scope and StackRox state.

    Every rejection happens here, before the LLM is called. An empty result
    covers missing access, a deployment outside the selected scope, a foreign
    deployment id and a CVE the deployment no longer carries.
    """
    if not app_settings.llm_enabled:
        raise ApiError(404, "llm_disabled")
    ns = await _visible_detail_pairs(current_user, sx_db, cluster, namespace)
    rows = await sx.get_deployment_cve_findings(sx_db, cve_id, str(deployment_id), ns) if ns else []
    if not rows:
        raise ApiError(404, "impact_analysis_not_affected")
    signal = (await require_threat_signals()).get(cve_id)
    deployment_pair = [(rows[0]["namespace"], rows[0]["cluster_name"])]
    proto_row = await sx.get_cve_protobuf_data(sx_db, cve_id, deployment_pair)
    description = None
    if proto_row and proto_row.get("serialized"):
        description = decode_cve_protobuf(proto_row["serialized"]).get("summary")
    return build_impact_context(cve_id, rows, description=description, is_kev=signal.is_kev)


@router.get("/{cve_id}/impact-analysis/preview", response_model=ImpactAnalysisPreview)
async def preview_impact_analysis(
    cve_id: str,
    deployment_id: UUID = Query(...),
    cluster: str | None = Query(None),
    namespace: str | None = Query(None),
    current_user: CurrentUser = Depends(get_current_user),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> ImpactAnalysisPreview:
    """Exactly the data a confirmed analysis would send, without calling the LLM."""
    context = await _impact_context(cve_id, deployment_id, cluster, namespace, current_user, sx_db)
    return context.preview


@router.post("/{cve_id}/impact-analysis", response_model=ImpactAnalysisResult)
async def run_impact_analysis(
    cve_id: str,
    body: ImpactAnalysisRequest,
    cluster: str | None = Query(None),
    namespace: str | None = Query(None),
    current_user: CurrentUser = Depends(get_current_user),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> ImpactAnalysisResult:
    """Run one LLM analysis for one deployment; nothing is persisted (ADR 0016)."""
    context = await _impact_context(cve_id, body.deployment_id, cluster, namespace, current_user, sx_db)
    await sx_db.close()
    logger.info(
        "LLM impact analysis requested",
        extra={
            "event": "impact_analysis",
            "cve_id": cve_id,
            "user_id": current_user.id,
            "images": len(context.preview.images),
            "findings": len(context.preview.findings),
            "context_chars": context.preview.context_chars,
        },
    )
    analysis, duration_ms = await llm_service.analyze(context.payload, language=get_language())
    return ImpactAnalysisResult(**context.preview.model_dump(), analysis=analysis, duration_ms=duration_ms)


@router.put("/{cve_id}/aliases", response_model=CveAliasesResponse)
async def update_cve_aliases(
    cve_id: str,
    body: CveAliasesUpdate,
    current_user: CurrentUser = Depends(require_sec_team),
    app_db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> CveAliasesResponse:
    aliases = await replace_aliases(app_db, sx_db, current_user, cve_id, body.aliases)
    return CveAliasesResponse(cve_id=cve_id, aliases=aliases)
