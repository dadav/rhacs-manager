"""Platform responsibility for confirmed deployment images (ADR 0013).

The sec team confirms per StackRox deployment a set of image repositories that the
platform team handles. A CVE occurrence belongs to the platform rule when cluster,
namespace, deployment id and exact repository all match; everything else belongs to
the namespace team (key ``namespace``). This module owns the single matching
function used by CVE list, detail, exports and remediation write validation.

A failed rule read is never treated as "no rules": readers get ``None`` and must show
``unknown`` without claiming complete coverage; writers raise 503.
"""

import logging
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from ..i18n import ApiError
from ..models.remediation import NAMESPACE_RESPONSIBILITY
from ..models.responsibility_rule import ResponsibilityRule
from ..stackrox import queries as sx

logger = logging.getLogger(__name__)

NAMESPACE_KEY = NAMESPACE_RESPONSIBILITY
RULE_KEY_PREFIX = "rule:"

# Per-occurrence labels.
LABEL_NAMESPACE = "namespace"
LABEL_PLATFORM = "platform"
LABEL_UNKNOWN = "unknown"
# Per-CVE label when both the namespace team and a platform rule are affected.
LABEL_MIXED = "mixed"

# (cluster_name, namespace, responsibility_key)
Target = tuple[str, str, str]


def rule_key(rule_id: UUID | str) -> str:
    return f"{RULE_KEY_PREFIX}{rule_id}"


def is_rule_key(key: str) -> bool:
    return key.startswith(RULE_KEY_PREFIX)


def repository(image_name: str | None) -> str | None:
    """Exact registry/path of an image reference, without tag or digest.

    ``registry:5000/team/grafana:1`` and ``registry:5000/team/grafana@sha256:...``
    both yield ``registry:5000/team/grafana``. The registry port is kept and no
    aliases (``docker.io``, ``library/``) are applied. Missing values, references
    without a path, or a bare digest yield ``None``, which never matches a rule.
    """
    path = (image_name or "").strip().partition("@")[0]
    prefix, slash, leaf = path.rpartition("/")
    name = leaf.partition(":")[0]
    if not prefix or not slash or not name:
        return None
    return f"{prefix}/{name}"


def inventory_repositories(image_names: list[str]) -> list[str]:
    """Sorted distinct repositories of a deployment's current images."""
    return sorted({repo for repo in (repository(name) for name in image_names) if repo})


def normalize_repositories(repositories: list[str]) -> list[str]:
    return sorted({repo.strip() for repo in repositories if repo and repo.strip()})


@dataclass(frozen=True)
class RuleInfo:
    id: UUID
    key: str
    cluster_name: str
    namespace: str
    deployment_id: str
    deployment_name: str
    repositories: tuple[str, ...]


@dataclass
class RuleIndex:
    rules: dict[str, RuleInfo] = field(default_factory=dict)
    lookup: dict[tuple[str, str, str, str], str] = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return not self.rules

    @property
    def deployment_ids(self) -> list[str]:
        return sorted({rule.deployment_id for rule in self.rules.values()})

    def key_for(self, cluster_name: str, namespace: str, deployment_id: str | None, image_name: str | None) -> str:
        repo = repository(image_name)
        if not deployment_id or repo is None:
            return NAMESPACE_KEY
        return self.lookup.get((cluster_name, namespace, str(deployment_id), repo), NAMESPACE_KEY)

    def rule_for_key(self, key: str) -> RuleInfo | None:
        return self.rules.get(key)


def build_index(rules: list[ResponsibilityRule]) -> RuleIndex:
    index = RuleIndex()
    for rule in rules:
        key = rule_key(rule.id)
        info = RuleInfo(
            id=rule.id,
            key=key,
            cluster_name=rule.cluster_name,
            namespace=rule.namespace,
            deployment_id=rule.deployment_id,
            deployment_name=rule.deployment_name,
            repositories=tuple(rule.repositories or []),
        )
        index.rules[key] = info
        for repo in info.repositories:
            index.lookup[(rule.cluster_name, rule.namespace, rule.deployment_id, repo)] = key
    return index


# Same transaction-scoped lock before rule writes and before remediation validation
# and insert, even when no rule exists yet. Read-only views never take it.
RESPONSIBILITY_LOCK_ID = 82014673


async def lock_responsibility(db: AsyncSession) -> None:
    """Serialize rule writes against remediation creation (PostgreSQL only).

    The advisory lock is released at the end of the caller's transaction; callers
    must not commit in between.
    """
    if db.get_bind().dialect.name != "postgresql":
        return
    await db.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": RESPONSIBILITY_LOCK_ID})


async def load_rule_index(db: AsyncSession) -> RuleIndex | None:
    """Current rules, or ``None`` when they cannot be read (never an empty index on error).

    The read runs inside a SAVEPOINT so a failure leaves the caller's transaction usable.
    """
    try:
        async with db.begin_nested():
            rules = list((await db.execute(select(ResponsibilityRule))).scalars().all())
    except SQLAlchemyError:
        logger.exception("responsibility_rules_read_failed")
        return None
    return build_index(rules)


async def require_rule_index(db: AsyncSession) -> RuleIndex:
    """Rule index for dependent writes; a read failure aborts the write with 503."""
    index = await load_rule_index(db)
    if index is None:
        raise ApiError(503, "responsibility_unavailable")
    return index


async def affected_targets(
    sx_db: AsyncSession,
    index: RuleIndex,
    cve_ids: list[str],
    namespaces: list[tuple[str, str]] | None,
) -> dict[str, set[Target]]:
    """Currently affected (cluster, namespace, key) targets per CVE in the given scope.

    ``namespaces`` are (namespace, cluster) pairs, ``None`` = all. One StackRox query
    for all CVEs. Without rules the existing pair query is used and every target
    carries the namespace key.
    """
    if not cve_ids:
        return {}
    if index.empty:
        pair_map = await sx.get_cve_namespace_cluster_map(sx_db, cve_ids, namespaces)
        return {cve_id: {(cluster, ns, NAMESPACE_KEY) for cluster, ns in pairs} for cve_id, pairs in pair_map.items()}
    rows = await sx.get_cve_responsibility_rows(sx_db, cve_ids, namespaces, index.deployment_ids)
    targets: dict[str, set[Target]] = {}
    for row in rows:
        key = index.key_for(row["cluster_name"], row["namespace"], row["deployment_id"], row["image_name"])
        targets.setdefault(row["cve_id"], set()).add((row["cluster_name"], row["namespace"], key))
    return targets


def deployment_targets(index: RuleIndex, deployments: list[dict]) -> set[Target]:
    """(cluster, namespace, key) targets of ``get_affected_deployments`` rows of one CVE."""
    return {
        (
            d["cluster_name"],
            d["namespace"],
            index.key_for(d["cluster_name"], d["namespace"], d.get("deployment_id"), d.get("image_name")),
        )
        for d in deployments
    }


def label_for_keys(keys: set[str]) -> str | None:
    """Per-CVE label from the set of affected responsibility keys in the visible scope.

    Only rule keys = platform (several rules alone are not mixed); rule keys plus the
    namespace key = mixed; only the namespace key = namespace.
    """
    if not keys:
        return None
    has_rule = any(is_rule_key(key) for key in keys)
    has_namespace = NAMESPACE_KEY in keys
    if has_rule and has_namespace:
        return LABEL_MIXED
    if has_rule:
        return LABEL_PLATFORM
    return LABEL_NAMESPACE


def occurrence_label(key: str) -> str:
    return LABEL_PLATFORM if is_rule_key(key) else LABEL_NAMESPACE


async def cve_labels(
    sx_db: AsyncSession,
    index: RuleIndex | None,
    cve_ids: list[str],
    namespaces: list[tuple[str, str]] | None,
) -> dict[str, str]:
    """Per-CVE responsibility label in the visible scope (never changes the CVE set)."""
    if not cve_ids:
        return {}
    if index is None:
        return dict.fromkeys(cve_ids, LABEL_UNKNOWN)
    if index.empty:
        return dict.fromkeys(cve_ids, LABEL_NAMESPACE)
    try:
        async with sx_db.begin_nested():
            targets = await affected_targets(sx_db, index, cve_ids, namespaces)
    except SQLAlchemyError:
        logger.exception("responsibility_occurrences_read_failed", extra={"cve_count": len(cve_ids)})
        return dict.fromkeys(cve_ids, LABEL_UNKNOWN)
    labels: dict[str, str] = {}
    for cve_id in cve_ids:
        label = label_for_keys({key for _cluster, _ns, key in targets.get(cve_id, set())})
        labels[cve_id] = label or LABEL_NAMESPACE
    return labels


def target_label(index: RuleIndex | None, key: str) -> dict:
    """Display fields for a remediation's responsibility key (historic keys included)."""
    if not is_rule_key(key):
        return {"responsibility": LABEL_NAMESPACE, "responsibility_deployment_name": None}
    rule = index.rule_for_key(key) if index is not None else None
    return {
        "responsibility": LABEL_PLATFORM,
        "responsibility_deployment_name": rule.deployment_name if rule else None,
    }
