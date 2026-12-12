"""Sec-team-only platform responsibility rules (ADR 0013)."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.middleware import CurrentUser, require_sec_team
from ..deps import get_app_db, get_stackrox_db
from ..schemas.responsibility_rule import (
    BulkAssignRequest,
    BulkAssignResult,
    RepositoryPreview,
    RepositorySuggestion,
    ResponsibilityRuleCreate,
    ResponsibilityRuleResponse,
    ResponsibilityRuleUpdate,
    ResponsibilityWorkload,
)
from ..services import responsibility_rule_service as rule_svc

router = APIRouter(prefix="/responsibility-rules", tags=["responsibility-rules"])


@router.get("/inventory", response_model=list[ResponsibilityWorkload])
async def search_inventory(
    q: str | None = Query(None, max_length=255),
    _: CurrentUser = Depends(require_sec_team),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> list[ResponsibilityWorkload]:
    return await rule_svc.search_inventory(sx_db, q)


@router.get("/repositories", response_model=list[RepositorySuggestion])
async def search_repositories(
    q: str = Query(..., min_length=2, max_length=255),
    _: CurrentUser = Depends(require_sec_team),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> list[RepositorySuggestion]:
    return await rule_svc.search_repositories(sx_db, q)


@router.get("/preview", response_model=RepositoryPreview)
async def preview_repository(
    repository: str = Query(..., min_length=1, max_length=512),
    _: CurrentUser = Depends(require_sec_team),
    db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> RepositoryPreview:
    return await rule_svc.preview_repository(db, sx_db, repository)


@router.post("/bulk", response_model=BulkAssignResult)
async def bulk_assign(
    body: BulkAssignRequest,
    current_user: CurrentUser = Depends(require_sec_team),
    db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> BulkAssignResult:
    result = await rule_svc.bulk_assign(db, sx_db, current_user, body)
    await db.commit()
    return result


@router.get("", response_model=list[ResponsibilityRuleResponse])
async def list_rules(
    _: CurrentUser = Depends(require_sec_team),
    db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> list[ResponsibilityRuleResponse]:
    return await rule_svc.list_rules(db, sx_db)


@router.post("", response_model=ResponsibilityRuleResponse, status_code=201)
async def create_rule(
    body: ResponsibilityRuleCreate,
    current_user: CurrentUser = Depends(require_sec_team),
    db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> ResponsibilityRuleResponse:
    response = await rule_svc.create_rule(db, sx_db, current_user, body)
    await db.commit()
    return response


@router.put("/{rule_id}", response_model=ResponsibilityRuleResponse)
async def update_rule(
    rule_id: UUID,
    body: ResponsibilityRuleUpdate,
    current_user: CurrentUser = Depends(require_sec_team),
    db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> ResponsibilityRuleResponse:
    response = await rule_svc.update_rule(db, sx_db, current_user, rule_id, body)
    await db.commit()
    return response


@router.delete("/{rule_id}", status_code=204)
async def delete_rule(
    rule_id: UUID,
    version: int = Query(..., ge=1),
    current_user: CurrentUser = Depends(require_sec_team),
    db: AsyncSession = Depends(get_app_db),
) -> None:
    await rule_svc.delete_rule(db, current_user, rule_id, version)
    await db.commit()
