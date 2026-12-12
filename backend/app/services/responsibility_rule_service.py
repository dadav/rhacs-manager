"""Sec-team management of platform responsibility rules (ADR 0013).

Every write validates against the current StackRox inventory: the deployment must
exist with the given cluster and namespace, and the selection must be a non-empty
subset of its current repositories. Writes take the responsibility advisory lock and
check the version under it, so a concurrent create, update or delete is a 409.
Never commits; the router commits.
"""

import logging
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.middleware import CurrentUser
from ..i18n import ApiError
from ..models.responsibility_rule import ResponsibilityRule
from ..models.user import User
from ..schemas.responsibility_rule import (
    ResponsibilityRuleCreate,
    ResponsibilityRuleResponse,
    ResponsibilityRuleUpdate,
    ResponsibilityWorkload,
)
from ..stackrox import queries as sx
from .audit_service import log_action
from .responsibility_service import inventory_repositories, lock_responsibility, normalize_repositories, rule_key

logger = logging.getLogger(__name__)


def _workload(entry: dict) -> ResponsibilityWorkload:
    return ResponsibilityWorkload(
        cluster_name=entry["cluster_name"],
        namespace=entry["namespace"],
        deployment_id=entry["deployment_id"],
        deployment_name=entry["deployment_name"],
        repositories=inventory_repositories(entry["image_names"]),
    )


async def search_inventory(sx_db: AsyncSession, query: str | None) -> list[ResponsibilityWorkload]:
    try:
        entries = await sx.search_deployment_inventory(sx_db, query)
    except SQLAlchemyError:
        logger.exception("responsibility_inventory_read_failed")
        raise ApiError(503, "responsibility_inventory_unavailable") from None
    return [_workload(entry) for entry in entries]


async def _inventory_for(sx_db: AsyncSession, deployment_ids: list[str]) -> dict[str, dict]:
    try:
        return await sx.get_deployment_inventory(sx_db, deployment_ids)
    except SQLAlchemyError:
        logger.exception("responsibility_inventory_read_failed")
        raise ApiError(503, "responsibility_inventory_unavailable") from None


def _response(rule: ResponsibilityRule, inventory: dict[str, dict] | None, creator_name: str | None):
    """Build the response; ``inventory`` None means StackRox was not readable (no missing flags)."""
    entry = inventory.get(rule.deployment_id) if inventory is not None else None
    deployment_missing = inventory is not None and entry is None
    if inventory is None:
        missing: list[str] = []
    elif entry is None:
        missing = list(rule.repositories)
    else:
        current = set(inventory_repositories(entry["image_names"]))
        missing = [repo for repo in rule.repositories if repo not in current]
    return ResponsibilityRuleResponse(
        id=str(rule.id),
        responsibility_key=rule_key(rule.id),
        cluster_name=rule.cluster_name,
        namespace=rule.namespace,
        deployment_id=rule.deployment_id,
        deployment_name=rule.deployment_name,
        repositories=list(rule.repositories),
        version=rule.version,
        missing_repositories=missing,
        deployment_missing=deployment_missing,
        created_by_name=creator_name,
        created_at=rule.created_at,
        updated_at=rule.updated_at,
    )


async def _creator_names(db: AsyncSession, rules: list[ResponsibilityRule]) -> dict[str, str]:
    ids = {rule.created_by for rule in rules if rule.created_by}
    if not ids:
        return {}
    users = (await db.execute(select(User).where(User.id.in_(ids)))).scalars().all()
    return {user.id: user.display_name for user in users}


async def list_rules(db: AsyncSession, sx_db: AsyncSession) -> list[ResponsibilityRuleResponse]:
    """All rules including orphaned ones; a StackRox failure only drops the missing markers."""
    rules = list(
        (
            await db.execute(
                select(ResponsibilityRule).order_by(
                    ResponsibilityRule.cluster_name,
                    ResponsibilityRule.namespace,
                    ResponsibilityRule.deployment_name,
                    ResponsibilityRule.deployment_id,
                )
            )
        )
        .scalars()
        .all()
    )
    inventory: dict[str, dict] | None
    try:
        inventory = await sx.get_deployment_inventory(sx_db, [rule.deployment_id for rule in rules])
    except SQLAlchemyError:
        logger.exception("responsibility_inventory_read_failed")
        inventory = None
    names = await _creator_names(db, rules)
    return [_response(rule, inventory, names.get(rule.created_by or "")) for rule in rules]


def _validated_selection(entry: dict, repositories: list[str]) -> list[str]:
    selection = normalize_repositories(repositories)
    allowed = set(inventory_repositories(entry["image_names"]))
    if not selection or not set(selection) <= allowed:
        raise ApiError(400, "responsibility_repositories_invalid")
    return selection


async def _load_rule_for_write(db: AsyncSession, rule_id: UUID, version: int) -> ResponsibilityRule:
    rule = (await db.execute(select(ResponsibilityRule).where(ResponsibilityRule.id == rule_id))).scalar_one_or_none()
    if rule is None or rule.version != version:
        # Removed or changed since the client loaded it.
        logger.info(
            "responsibility_rule_version_conflict",
            extra={"rule_id": str(rule_id), "expected_version": version, "found": rule.version if rule else None},
        )
        raise ApiError(409, "responsibility_rule_version_conflict")
    return rule


async def create_rule(
    db: AsyncSession, sx_db: AsyncSession, current_user: CurrentUser, body: ResponsibilityRuleCreate
) -> ResponsibilityRuleResponse:
    inventory = await _inventory_for(sx_db, [body.deployment_id])
    entry = inventory.get(body.deployment_id)
    if entry is None:
        raise ApiError(404, "responsibility_deployment_not_found")
    if (entry["cluster_name"], entry["namespace"]) != (body.cluster_name, body.namespace):
        raise ApiError(400, "responsibility_deployment_mismatch")
    selection = _validated_selection(entry, body.repositories)

    await lock_responsibility(db)
    existing = (
        await db.execute(
            select(ResponsibilityRule.id).where(
                ResponsibilityRule.cluster_name == body.cluster_name,
                ResponsibilityRule.namespace == body.namespace,
                ResponsibilityRule.deployment_id == body.deployment_id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ApiError(409, "responsibility_rule_duplicate")

    now = datetime.utcnow()
    rule = ResponsibilityRule(
        cluster_name=body.cluster_name,
        namespace=body.namespace,
        deployment_id=body.deployment_id,
        deployment_name=entry["deployment_name"],
        repositories=selection,
        version=1,
        created_by=current_user.id,
        created_at=now,
        updated_at=now,
    )
    db.add(rule)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        logger.info("responsibility_rule_create_race_duplicate", extra={"deployment_id": body.deployment_id})
        raise ApiError(409, "responsibility_rule_duplicate") from None

    await log_action(
        db,
        current_user.id,
        "responsibility_rule_created",
        "responsibility_rule",
        str(rule.id),
        {
            "cluster_name": rule.cluster_name,
            "namespace": rule.namespace,
            "deployment_id": rule.deployment_id,
            "deployment_name": rule.deployment_name,
            "repositories": selection,
        },
    )
    logger.info(
        "responsibility_rule_created",
        extra={"rule_id": str(rule.id), "deployment_id": rule.deployment_id, "user_id": current_user.id},
    )
    return _response(rule, inventory, current_user.display_name)


async def update_rule(
    db: AsyncSession,
    sx_db: AsyncSession,
    current_user: CurrentUser,
    rule_id: UUID,
    body: ResponsibilityRuleUpdate,
) -> ResponsibilityRuleResponse:
    await lock_responsibility(db)
    rule = await _load_rule_for_write(db, rule_id, body.version)
    inventory = await _inventory_for(sx_db, [rule.deployment_id])
    entry = inventory.get(rule.deployment_id)
    if entry is None or (entry["cluster_name"], entry["namespace"]) != (rule.cluster_name, rule.namespace):
        raise ApiError(404, "responsibility_deployment_not_found")
    selection = _validated_selection(entry, body.repositories)

    before = list(rule.repositories)
    rule.repositories = selection
    rule.deployment_name = entry["deployment_name"]
    rule.version = rule.version + 1
    rule.updated_at = datetime.utcnow()
    await db.flush()
    await log_action(
        db,
        current_user.id,
        "responsibility_rule_updated",
        "responsibility_rule",
        str(rule.id),
        {
            "cluster_name": rule.cluster_name,
            "namespace": rule.namespace,
            "deployment_id": rule.deployment_id,
            "old_repositories": before,
            "new_repositories": selection,
        },
    )
    logger.info(
        "responsibility_rule_updated",
        extra={"rule_id": str(rule.id), "version": rule.version, "user_id": current_user.id},
    )
    names = await _creator_names(db, [rule])
    return _response(rule, inventory, names.get(rule.created_by or ""))


async def delete_rule(db: AsyncSession, current_user: CurrentUser, rule_id: UUID, version: int) -> None:
    """Remove the rule only; remediations keep their historical key."""
    await lock_responsibility(db)
    rule = await _load_rule_for_write(db, rule_id, version)
    details = {
        "cluster_name": rule.cluster_name,
        "namespace": rule.namespace,
        "deployment_id": rule.deployment_id,
        "deployment_name": rule.deployment_name,
        "old_repositories": list(rule.repositories),
    }
    await db.delete(rule)
    await db.flush()
    await log_action(db, current_user.id, "responsibility_rule_deleted", "responsibility_rule", str(rule_id), details)
    logger.info("responsibility_rule_deleted", extra={"rule_id": str(rule_id), "user_id": current_user.id})
