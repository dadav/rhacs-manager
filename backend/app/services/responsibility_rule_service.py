"""Sec-team management of platform responsibility rules (ADR 0013).

Every write validates against the current StackRox inventory: the deployment must
exist with the given cluster and namespace, and the selection must be a non-empty
subset of its current repositories. Writes take the responsibility advisory lock and
check the version under it, so a concurrent create, update or delete is a 409.
Bulk assignment adds one exact repository to explicitly confirmed deployments; it
never widens the confirmed set and rejects the whole change when any target's
inventory or rule state differs from the preview.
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
    BulkAssignRequest,
    BulkAssignResult,
    RepositoryPreview,
    RepositoryPreviewItem,
    RepositorySuggestion,
    ResponsibilityRuleCreate,
    ResponsibilityRuleResponse,
    ResponsibilityRuleUpdate,
    ResponsibilityWorkload,
)
from ..stackrox import queries as sx
from .audit_service import log_action
from .responsibility_service import (
    inventory_repositories,
    lock_responsibility,
    normalize_repositories,
    repository,
    rule_key,
)

logger = logging.getLogger(__name__)

REPOSITORY_SUGGESTION_LIMIT = 50

# (cluster_name, namespace, deployment_id)
DeploymentIdentity = tuple[str, str, str]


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


def _exact_repository(value: str) -> str:
    """The value itself when it already is a normalized repository, else 400."""
    candidate = value.strip()
    if repository(candidate) != candidate:
        raise ApiError(400, "responsibility_repository_invalid")
    return candidate


async def search_repositories(sx_db: AsyncSession, query: str) -> list[RepositorySuggestion]:
    """Distinct current repositories containing ``query`` (case-insensitive), with deployment counts."""
    try:
        image_deployments = await sx.get_image_name_deployments(sx_db, query)
    except SQLAlchemyError:
        logger.exception("responsibility_inventory_read_failed")
        raise ApiError(503, "responsibility_inventory_unavailable") from None
    needle = query.strip().lower()
    deployments_by_repo: dict[str, set[str]] = {}
    for image_name, deployment_ids in image_deployments.items():
        repo = repository(image_name)
        if repo and needle in repo.lower():
            deployments_by_repo.setdefault(repo, set()).update(deployment_ids)
    return [
        RepositorySuggestion(repository=repo, deployment_count=len(deployments_by_repo[repo]))
        for repo in sorted(deployments_by_repo)[:REPOSITORY_SUGGESTION_LIMIT]
    ]


async def _repository_inventory(sx_db: AsyncSession, repo: str) -> list[dict]:
    """Current deployments whose images include ``repo`` exactly, stably sorted."""
    try:
        candidates = await sx.get_repository_inventory_candidates(sx_db, repo)
    except SQLAlchemyError:
        logger.exception("responsibility_inventory_read_failed")
        raise ApiError(503, "responsibility_inventory_unavailable") from None
    entries = [entry for entry in candidates if repo in inventory_repositories(entry["image_names"])]
    return sorted(entries, key=lambda e: (e["cluster_name"], e["namespace"], e["deployment_name"], e["deployment_id"]))


async def _rules_by_identity(
    db: AsyncSession, deployment_ids: list[str]
) -> dict[DeploymentIdentity, ResponsibilityRule]:
    if not deployment_ids:
        return {}
    rules = (
        (await db.execute(select(ResponsibilityRule).where(ResponsibilityRule.deployment_id.in_(deployment_ids))))
        .scalars()
        .all()
    )
    return {(rule.cluster_name, rule.namespace, rule.deployment_id): rule for rule in rules}


def _entry_identity(entry: dict) -> DeploymentIdentity:
    return (entry["cluster_name"], entry["namespace"], entry["deployment_id"])


async def preview_repository(db: AsyncSession, sx_db: AsyncSession, repository_name: str) -> RepositoryPreview:
    """Every current deployment running the exact repository with its rule state; never capped."""
    repo = _exact_repository(repository_name)
    entries = await _repository_inventory(sx_db, repo)
    try:
        rules = await _rules_by_identity(db, [entry["deployment_id"] for entry in entries])
    except SQLAlchemyError:
        logger.exception("responsibility_rules_read_failed")
        raise ApiError(503, "responsibility_unavailable") from None
    items = []
    for entry in entries:
        rule = rules.get(_entry_identity(entry))
        if rule is None:
            status = "new"
        elif repo in rule.repositories:
            status = "assigned"
        else:
            status = "extend"
        items.append(
            RepositoryPreviewItem(
                **_workload(entry).model_dump(),
                status=status,
                rule_id=str(rule.id) if rule else None,
                rule_version=rule.version if rule else None,
            )
        )
    logger.info("responsibility_repository_previewed", extra={"repository": repo, "deployments": len(items)})
    return RepositoryPreview(repository=repo, items=items)


def _bulk_conflict(reason: str, target: DeploymentIdentity) -> ApiError:
    logger.info(
        "responsibility_bulk_conflict",
        extra={"reason": reason, "cluster_name": target[0], "namespace": target[1], "deployment_id": target[2]},
    )
    return ApiError(409, "responsibility_bulk_conflict")


async def bulk_assign(
    db: AsyncSession, sx_db: AsyncSession, current_user: CurrentUser, body: BulkAssignRequest
) -> BulkAssignResult:
    """Add one repository to the confirmed deployments in a single transaction.

    Every target is checked against the current inventory and the rule state seen by
    the preview before anything changes; any difference rejects the whole request.
    """
    repo = _exact_repository(body.repository)
    identities = [(target.cluster_name, target.namespace, target.deployment_id) for target in body.targets]
    if len(set(identities)) != len(identities):
        raise ApiError(400, "responsibility_bulk_duplicate_targets")

    await lock_responsibility(db)
    inventory = await _inventory_for(sx_db, [target.deployment_id for target in body.targets])
    rules = await _rules_by_identity(db, [target.deployment_id for target in body.targets])

    to_create: list[dict] = []
    to_extend: list[tuple[ResponsibilityRule, dict]] = []
    unchanged = 0
    for target, identity in zip(body.targets, identities, strict=True):
        entry = inventory.get(target.deployment_id)
        if entry is None or _entry_identity(entry) != identity:
            raise _bulk_conflict("deployment_changed", identity)
        if repo not in inventory_repositories(entry["image_names"]):
            raise _bulk_conflict("repository_missing", identity)
        rule = rules.get(identity)
        if target.rule_id is None:
            if rule is not None:
                raise _bulk_conflict("rule_created", identity)
            to_create.append(entry)
            continue
        if rule is None or str(rule.id) != target.rule_id or rule.version != target.rule_version:
            raise _bulk_conflict("rule_changed", identity)
        if repo in rule.repositories:
            unchanged += 1
        else:
            to_extend.append((rule, entry))

    now = datetime.utcnow()
    created_rules = [
        ResponsibilityRule(
            cluster_name=entry["cluster_name"],
            namespace=entry["namespace"],
            deployment_id=entry["deployment_id"],
            deployment_name=entry["deployment_name"],
            repositories=[repo],
            version=1,
            created_by=current_user.id,
            created_at=now,
            updated_at=now,
        )
        for entry in to_create
    ]
    db.add_all(created_rules)
    extended_before: list[tuple[ResponsibilityRule, list[str]]] = []
    for rule, entry in to_extend:
        extended_before.append((rule, list(rule.repositories)))
        rule.repositories = normalize_repositories([*rule.repositories, repo])
        rule.deployment_name = entry["deployment_name"]
        rule.version = rule.version + 1
        rule.updated_at = now
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        logger.info("responsibility_bulk_race_duplicate", extra={"repository": repo})
        raise ApiError(409, "responsibility_bulk_conflict") from None

    for rule in created_rules:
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
                "repositories": [repo],
                "bulk_repository": repo,
            },
        )
    for rule, before in extended_before:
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
                "new_repositories": list(rule.repositories),
                "bulk_repository": repo,
            },
        )
    logger.info(
        "responsibility_bulk_assigned",
        extra={
            "repository": repo,
            "created_count": len(created_rules),
            "extended": len(extended_before),
            "unchanged": unchanged,
            "user_id": current_user.id,
        },
    )
    return BulkAssignResult(created=len(created_rules), extended=len(extended_before), unchanged=unchanged)
