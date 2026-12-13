from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.middleware import CurrentUser, get_current_user
from ..deps import get_app_db, get_stackrox_db
from ..i18n import ApiError
from ..models.cve_priority import CvePriority
from ..models.global_settings import GlobalSettings
from ..models.risk_acceptance import RiskAcceptance, RiskStatus
from ..schemas.cve import (
    ImageCveDetail,
    ImageCveTimelinePoint,
    ImageDetailResponse,
    ImageLayer,
    SeverityLevel,
)
from ..services.cve_alias_service import enrich_aliases
from ..services.cve_filter_service import (
    fetch_filtered_cves,
    require_threat_signals,
    resolve_view_thresholds,
    threshold_bypass_ids,
)
from ..stackrox import queries as sx

router = APIRouter(prefix="/images", tags=["images"])


async def _get_settings(db: AsyncSession) -> GlobalSettings | None:
    r = await db.execute(select(GlobalSettings).limit(1))
    return r.scalar_one_or_none()


@router.get("/{image_id:path}", response_model=ImageDetailResponse)
async def get_image_detail(
    image_id: str,
    cluster: str | None = Query(None),
    namespace: str | None = Query(None),
    ignore_thresholds: bool = Query(False),
    current_user: CurrentUser = Depends(get_current_user),
    app_db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> ImageDetailResponse:
    """Get detailed information about a single container image.

    The CVE list (and the counts derived from it) uses the canonical /cves set
    restricted to the namespaces running this image, so suppression, remediated
    hiding and the KEV threshold bypass match the CVE list.
    """
    meta = await sx.get_image_metadata(sx_db, image_id)
    layers = await sx.get_image_layers(sx_db, image_id)
    timeline = await sx.get_image_cve_timeline(sx_db, image_id)

    if meta is None:
        raise ApiError(404, "image_not_found")
    signals = await require_threat_signals()

    # Resolve thresholds and namespace visibility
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
            namespaces_list = []
        else:
            namespaces_list = narrow_namespaces(current_user.namespaces, cluster, namespace)

    # Always-show CVEs (prioritized + active risk acceptances)
    prio_result = await app_db.execute(select(CvePriority.cve_id))
    always_show: set[str] = {row[0] for row in prio_result}
    ra_result = await app_db.execute(
        select(RiskAcceptance.cve_id).where(
            RiskAcceptance.status.in_([RiskStatus.requested, RiskStatus.approved]),
        )
    )
    always_show = threshold_bypass_ids(always_show, {row[0] for row in ra_result})

    # Canonical CVE set in the namespaces running this image; empty means none, never all.
    cve_rows: list[dict] = []
    image_namespaces = await sx.get_image_namespaces(sx_db, image_id)
    if image_namespaces:
        candidates = await fetch_filtered_cves(
            current_user,
            app_db,
            sx_db,
            cluster=cluster,
            namespace=namespace,
            restrict_namespaces=image_namespaces,
            ignore_thresholds=ignore_thresholds,
            include_kev=True,
            threat_signals=signals,
            include_component_names=False,
        )
        if candidates:
            cve_rows = await sx.get_cves_for_image(
                sx_db,
                image_id,
                namespaces_list,
                min_cvss,
                min_epss,
                always_show,
                allowed_cve_ids=[c.cve_id for c in candidates],
            )

    cves = [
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
        for r in cve_rows
    ]

    await enrich_aliases(app_db, cves)

    # Compute severity counts from CVE list
    critical = sum(1 for c in cves if c.severity == SeverityLevel.CRITICAL)
    high = sum(1 for c in cves if c.severity == SeverityLevel.IMPORTANT)
    medium = sum(1 for c in cves if c.severity == SeverityLevel.MODERATE)
    low = sum(1 for c in cves if c.severity in (SeverityLevel.LOW, SeverityLevel.UNKNOWN))
    fixable_count = sum(1 for c in cves if c.fixable)

    return ImageDetailResponse(
        image_id=meta["id"],
        name_fullname=meta["name_fullname"] or meta["id"],
        name_registry=meta.get("name_registry"),
        name_remote=meta.get("name_remote"),
        name_tag=meta.get("name_tag"),
        os=meta.get("scan_operatingsystem"),
        created=meta.get("metadata_v1_created"),
        last_scanned=meta.get("scan_scantime"),
        last_updated=meta.get("lastupdated"),
        docker_user=meta.get("metadata_v1_user"),
        risk_score=float(meta.get("riskscore") or 0),
        # From the shown CVE list (scope-independent scores), not StackRox's per-image
        # topcvss, which keeps stale values until the image is rescanned.
        top_cvss=max((c.cvss for c in cves), default=0.0),
        component_count=int(meta.get("components") or 0),
        cve_count=len(cves),
        fixable_cves=fixable_count,
        critical_cves=critical,
        high_cves=high,
        medium_cves=medium,
        low_cves=low,
        layers=[
            ImageLayer(idx=row["idx"], instruction=row["instruction"] or "", value=row["value"] or "") for row in layers
        ],
        cve_timeline=[
            ImageCveTimelinePoint(
                month=str(t["month"]),
                critical=int(t["critical"]),
                important=int(t["important"]),
                moderate=int(t["moderate"]),
                low=int(t["low"]),
            )
            for t in timeline
        ],
        cves=cves,
    )
