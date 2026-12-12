import logging
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.middleware import CurrentUser, get_current_user
from ..deps import get_app_db, get_stackrox_db
from ..mail import service as mail_svc
from ..models.escalation import Escalation
from ..models.global_settings import GlobalSettings
from ..schemas.cve import CveCommentCreate, CveCommentResponse
from ..services.cve_alias_service import enrich_aliases, load_aliases
from ..services.escalation_preview import UpcomingEscalation, compute_upcoming_escalations, filter_upcoming_escalations
from ..services.escalation_workspace import (
    add_current_escalation_comment,
    load_remediation_context,
    search_active_workspace,
)
from ..stackrox import queries as sx
from ._scope import narrow_namespaces

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/escalations", tags=["escalations"])


async def _get_settings(db: AsyncSession) -> GlobalSettings | None:
    result = await db.execute(select(GlobalSettings).limit(1))
    return result.scalar_one_or_none()


@router.get("")
async def list_escalations(
    cluster: str | None = Query(None),
    namespace: str | None = Query(None),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_app_db),
) -> list[dict]:
    query = select(Escalation).order_by(Escalation.triggered_at.desc())
    if not current_user.can_see_all_namespaces:
        if not current_user.has_namespaces:
            return []
        scoped = narrow_namespaces(current_user.namespaces, cluster, namespace)
        query = query.where(tuple_(Escalation.namespace, Escalation.cluster_name).in_(scoped))
    else:
        if cluster:
            query = query.where(Escalation.cluster_name == cluster)
        if namespace:
            query = query.where(Escalation.namespace == namespace)

    result = await db.execute(query)
    escalations = result.scalars().all()
    aliases = await load_aliases(db, [e.cve_id for e in escalations])

    return [
        {
            "id": str(e.id),
            "cve_id": e.cve_id,
            "aliases": aliases.get(e.cve_id, []),
            "namespace": e.namespace,
            "cluster_name": e.cluster_name,
            "level": e.level,
            "triggered_at": e.triggered_at.isoformat(),
            "notified": e.notified,
        }
        for e in escalations
    ]


class PlatformRemediationItem(BaseModel):
    responsibility_key: str
    status: str


class ActiveEscalationRow(BaseModel):
    id: str
    cve_id: str
    aliases: list[str] = []
    namespace: str
    cluster_name: str
    level: int
    triggered_at: str
    notified: bool
    contacted: bool | None
    # CVE-level scores; None when StackRox could not be read or no longer knows the CVE.
    severity: int | None = None
    cvss: float | None = None
    epss_probability: float | None = None
    # Namespace-team remediation of this exact (cve, namespace, cluster) case; status None means none exists.
    remediation_status: str | None = None
    remediation_assignee_name: str | None = None
    remediation_target_date: str | None = None
    # Platform-team remediations of the same pair (ADR 0013), sorted by key.
    platform_remediations: list[PlatformRemediationItem] = []


class ContactCounts(BaseModel):
    needs_action: int
    contacted: int


class ActiveSearchResponse(BaseModel):
    items: list[ActiveEscalationRow]
    total: int
    page: int
    page_size: int
    contact_counts: ContactCounts | None


class UpcomingSearchResponse(BaseModel):
    items: list[UpcomingEscalation]
    total: int
    page: int
    page_size: int


@router.get("/active/search", response_model=ActiveSearchResponse)
async def search_active_escalations(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: str | None = Query(None),
    level: int | None = Query(None, ge=1, le=3),
    email_status: Literal["notified", "pending"] | None = Query(None),
    contact_status: Literal["needs_action", "contacted"] | None = Query(None),
    has_remediation: bool | None = Query(None),
    cluster: str | None = Query(None),
    namespace: str | None = Query(None),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> ActiveSearchResponse:
    can_see_all = current_user.can_see_all_namespaces
    if not can_see_all and not current_user.has_namespaces:
        return ActiveSearchResponse(
            items=[],
            total=0,
            page=page,
            page_size=page_size,
            contact_counts=None,
        )

    namespaces = narrow_namespaces(current_user.namespaces, cluster, namespace) if not can_see_all else []

    rows, total, counts = await search_active_workspace(
        db,
        can_see_all=can_see_all,
        namespaces=namespaces,
        cluster=cluster,
        namespace=namespace,
        search=search,
        level=level,
        email_status=email_status,
        contact_status=contact_status if current_user.is_sec_team else None,
        page=page,
        page_size=page_size,
        has_remediation=has_remediation,
    )

    remediations = await load_remediation_context(db, rows)
    facts: dict[str, dict] = {}
    try:
        facts = await sx.get_cve_facts_bulk(sx_db, sorted({r.cve_id for r in rows}))
    except Exception:
        # Scores are triage context only; the queue must still load without StackRox.
        logger.warning(
            "Active escalation queue: StackRox score read failed, returning rows without scores",
            extra={"row_count": len(rows)},
            exc_info=True,
        )

    def _row(r) -> ActiveEscalationRow:
        fact = facts.get(r.cve_id)
        remediation = remediations.get((r.cve_id, r.namespace, r.cluster_name))
        return ActiveEscalationRow(
            id=str(r.id),
            cve_id=r.cve_id,
            namespace=r.namespace,
            cluster_name=r.cluster_name,
            level=r.level,
            triggered_at=r.triggered_at.isoformat(),
            notified=r.notified,
            contacted=r.contacted if current_user.is_sec_team else None,
            severity=fact["severity"] if fact else None,
            cvss=fact["cvss"] if fact else None,
            epss_probability=fact["epss_probability"] if fact else None,
            remediation_status=remediation.status if remediation else None,
            remediation_assignee_name=remediation.assignee_name if remediation else None,
            remediation_target_date=(
                remediation.target_date.isoformat() if remediation and remediation.target_date else None
            ),
            platform_remediations=[
                PlatformRemediationItem(responsibility_key=p.responsibility_key, status=p.status)
                for p in (remediation.platform_remediations if remediation else ())
            ],
        )

    items = [_row(r) for r in rows]
    await enrich_aliases(db, items)
    return ActiveSearchResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        contact_counts=ContactCounts(**counts) if current_user.is_sec_team else None,
    )


async def _upcoming_namespaces(
    current_user: CurrentUser,
    sx_db: AsyncSession,
    cluster: str | None,
    namespace: str | None,
) -> list[tuple[str, str]] | None:
    """Resolve the pair scope for upcoming escalations.

    None means org-wide; an empty list means nothing is visible (no namespaces, or
    the filter matches none of them).
    """
    if current_user.can_see_all_namespaces:
        if cluster or namespace:
            from ..stackrox import queries as sx

            all_ns = await sx.list_namespaces(sx_db)
            return narrow_namespaces(
                [(r["namespace"], r["cluster_name"]) for r in all_ns],
                cluster,
                namespace,
            )
        return None
    return narrow_namespaces(current_user.namespaces, cluster, namespace)


@router.get("/upcoming", response_model=list[UpcomingEscalation])
async def list_upcoming_escalations(
    cluster: str | None = Query(None),
    namespace: str | None = Query(None),
    current_user: CurrentUser = Depends(get_current_user),
    app_db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> list[UpcomingEscalation]:
    settings = await _get_settings(app_db)
    if not settings:
        return []

    namespaces = await _upcoming_namespaces(current_user, sx_db, cluster, namespace)
    return await compute_upcoming_escalations(sx_db, app_db, namespaces, settings)


@router.get("/upcoming/search", response_model=UpcomingSearchResponse)
async def search_upcoming_escalations(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: str | None = Query(None),
    next_level: int | None = Query(None, ge=1, le=3),
    severity: int | None = Query(None, ge=0, le=4),
    days_max: int | None = Query(None, ge=1),
    cluster: str | None = Query(None),
    namespace: str | None = Query(None),
    current_user: CurrentUser = Depends(get_current_user),
    app_db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> UpcomingSearchResponse:
    settings = await _get_settings(app_db)
    if not settings:
        return UpcomingSearchResponse(items=[], total=0, page=page, page_size=page_size)

    namespaces = await _upcoming_namespaces(current_user, sx_db, cluster, namespace)
    items = await compute_upcoming_escalations(sx_db, app_db, namespaces, settings)

    paged, total = filter_upcoming_escalations(
        items,
        search=search,
        next_level=next_level,
        severity=severity,
        days_max=days_max,
        page=page,
        page_size=page_size,
    )
    return UpcomingSearchResponse(items=paged, total=total, page=page, page_size=page_size)


@router.post("/{escalation_id}/comments", response_model=CveCommentResponse, status_code=201)
async def add_escalation_comment(
    escalation_id: UUID,
    body: CveCommentCreate,
    background_tasks: BackgroundTasks,
    current_user: CurrentUser = Depends(get_current_user),
    app_db: AsyncSession = Depends(get_app_db),
) -> CveCommentResponse:
    response, email_jobs = await add_current_escalation_comment(
        app_db,
        current_user=current_user,
        escalation_id=escalation_id,
        message=body.message,
        content=body.content,
    )
    if email_jobs:
        background_tasks.add_task(mail_svc.send_mention_emails, email_jobs)
    return response
