"""Shared CVE list fetching and filtering logic used by cves.py and exports.py."""

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatch
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.middleware import CurrentUser
from ..i18n import ApiError
from ..models.cve_priority import CvePriority
from ..models.global_settings import GlobalSettings
from ..models.remediation import Remediation, RemediationStatus
from ..models.risk_acceptance import RiskAcceptance, RiskStatus
from ..models.suppression_rule import (
    SuppressionRule,
    SuppressionStatus,
    SuppressionType,
)
from ..routers._scope import narrow_namespaces
from ..schemas.cve import CveListItem, SeverityLevel, VulnOrigin
from ..stackrox import queries as sx
from ..stackrox import ui_snapshots
from ..stackrox.threat_signals import ThreatSignals, ThreatSignalsUnavailable, get_threat_signals
from ..stackrox.vuln_origin import origin_names
from . import responsibility_service as rsp
from .cve_access import fixed_remediation_cve_ids
from .cve_alias_service import enrich_aliases, matches_cve_search
from .cve_subscription_service import subscribed_cve_ids
from .risk_acceptance_service import get_scope_namespaces

logger = logging.getLogger(__name__)


async def _get_settings(db: AsyncSession) -> GlobalSettings | None:
    r = await db.execute(select(GlobalSettings).limit(1))
    return r.scalar_one_or_none()


def resolve_view_thresholds(
    current_user: CurrentUser,
    settings: GlobalSettings | None,
    ignore_thresholds: bool,
) -> tuple[float, float]:
    """(min_cvss, min_epss) floor for an interactive CVE view.

    Sec team never gets a floor. Any other user gets the global thresholds
    unless they opted out for this request via ``ignore_thresholds``. The
    opt-out only removes noise filtering; namespace visibility is unaffected.
    Background jobs (alerts, digests, escalations, snapshots, badges) must not
    use this and keep reading the global thresholds directly.
    """
    if current_user.is_sec_team:
        return 0.0, 0.0
    if ignore_thresholds:
        logger.debug("CVE view thresholds ignored by user_id=%s", current_user.id)
        return 0.0, 0.0
    if settings is None:
        return 0.0, 0.0
    return float(settings.min_cvss_score), float(settings.min_epss_score)


async def require_threat_signals() -> ThreatSignals:
    """Fresh threat-signal snapshot for an opted-in interactive view, else ``ApiError(503)``.

    Background jobs must not use this: they either never read signals or handle
    ``ThreatSignalsUnavailable`` themselves (``cve_snapshot`` skips its run).
    """
    try:
        return await get_threat_signals()
    except ThreatSignalsUnavailable as exc:
        logger.warning(
            "threat_signals_unavailable",
            extra={"reason": exc.reason, "age_seconds": round(exc.age_seconds) if exc.age_seconds else None},
        )
        raise ApiError(503, "threat_signals_unavailable") from exc


def threshold_bypass_ids(
    priority_cve_ids: Iterable[str],
    risk_acceptance_cve_ids: Iterable[str],
) -> set[str]:
    """CVE ids that bypass the CVSS/EPSS floor (the SQL ``always_show`` set).

    Only manually prioritized CVEs and CVEs with active risk acceptances bypass.
    Threat signals (CISA KEV, ransomware) never bypass the floor; they only label
    CVEs and drive the explicit ``kev_only`` / ``ransomware_only`` filters.
    This only skips the noise floor; scoped SQL still decides membership.
    """
    return set(priority_cve_ids) | set(risk_acceptance_cve_ids)


async def load_applicable_acceptances(
    app_db: AsyncSession,
    pairs: list[tuple[str, str]] | None,
) -> dict[str, RiskAcceptance]:
    """Active (requested/approved) risk acceptances that apply to a resolved view scope.

    ``pairs`` is the already authorized and narrowed (namespace, cluster) scope.
    ``None`` means an unrestricted all-namespace view and keeps every active RA;
    an empty list means no scope and returns nothing. Otherwise an RA applies when
    its scope is global (``mode=all`` or legacy empty scope) or overlaps a pair.
    The creator never widens applicability. The result feeds the threshold bypass
    and the per-CVE risk status, so foreign RAs never change membership or labels.
    With several applicable RAs for one CVE the last loaded one wins.
    """
    if pairs is not None and not pairs:
        return {}
    wanted = None if pairs is None else set(pairs)
    result = await app_db.execute(
        select(RiskAcceptance).where(RiskAcceptance.status.in_([RiskStatus.requested, RiskStatus.approved]))
    )
    acceptances: dict[str, RiskAcceptance] = {}
    for ra in result.scalars().all():
        scope_pairs = get_scope_namespaces(ra.scope)
        if wanted is not None and scope_pairs and not scope_pairs & wanted:
            continue
        acceptances[ra.cve_id] = ra
    return acceptances


def _matches_component_rule(rule: SuppressionRule, components: list[tuple[str, str]]) -> bool:
    """Check if any (name, version) pair matches a component suppression rule."""
    for comp_name, comp_version in components:
        if comp_name != rule.component_name:
            continue
        if rule.version_pattern is None:
            return True
        if fnmatch(comp_version, rule.version_pattern):
            return True
    return False


def _is_cve_suppressed_by_rules(
    cve_id: str,
    rules: list[SuppressionRule],
    cve_namespace_map: dict[str, set[tuple[str, str]]],
    user_namespaces: set[tuple[str, str]] | None,
) -> bool:
    """Check if a CVE is fully suppressed for the user's visible namespaces.

    A CVE is suppressed if every (cluster, namespace) pair where the CVE appears
    in the user's view is covered by at least one approved rule's scope.
    """
    matching_rules = [r for r in rules if r.cve_id == cve_id]
    if not matching_rules:
        return False

    # If any rule has global scope, CVE is suppressed everywhere
    for rule in matching_rules:
        scope = rule.scope or {"mode": "all", "targets": []}
        if scope.get("mode") == "all":
            return True

    # For namespace-scoped rules, collect all covered (cluster, namespace) pairs
    covered: set[tuple[str, str]] = set()
    for rule in matching_rules:
        scope = rule.scope or {"mode": "all", "targets": []}
        if scope.get("mode") == "namespace":
            for target in scope.get("targets", []):
                covered.add((target["cluster_name"], target["namespace"]))

    # Get where this CVE appears
    cve_locations = cve_namespace_map.get(cve_id, set())
    if not cve_locations:
        return False

    # Narrow to user's visible namespaces
    visible_locations = cve_locations & user_namespaces if user_namespaces is not None else cve_locations

    if not visible_locations:
        return False

    # Suppressed only if ALL visible locations are covered
    return visible_locations.issubset(covered)


def is_location_suppressed(
    cve_id: str,
    namespace: str,
    cluster_name: str,
    components: list[tuple[str, str]],
    cve_rules: list[SuppressionRule],
    component_rules: list[SuppressionRule],
) -> bool:
    """Whether approved rules hide ``cve_id`` in one (namespace, cluster) location.

    Per-location counterpart of ``_compute_suppressed_cves`` (which answers "hidden
    in the user's whole view"): a global CVE rule, a namespace-scoped CVE rule
    covering this namespace, or a component rule matching a component present
    here. A user sees the CVE in /cves iff at least one of their locations is not
    suppressed, so alerting only about unsuppressed locations stays consistent.
    """
    for rule in cve_rules:
        if rule.cve_id != cve_id:
            continue
        scope = rule.scope or {"mode": "all", "targets": []}
        if scope.get("mode") == "all":
            return True
        for target in scope.get("targets", []):
            if target.get("namespace") == namespace and target.get("cluster_name") == cluster_name:
                return True
    return any(_matches_component_rule(rule, components) for rule in component_rules)


def scoped_cve_rule_locations(cve_rules: list[SuppressionRule]) -> list[tuple[str, str, str]]:
    """(cve_id, namespace, cluster_name) triples hidden by namespace-scoped CVE rules.

    Org-wide rules (``mode == "all"`` or no scope) are not listed: they suppress the
    CVE everywhere and are handled by the org-wide suppressed set.
    """
    locations: set[tuple[str, str, str]] = set()
    for rule in cve_rules:
        scope = rule.scope or {"mode": "all", "targets": []}
        if not rule.cve_id or scope.get("mode") == "all":
            continue
        for target in scope.get("targets", []):
            namespace, cluster_name = target.get("namespace"), target.get("cluster_name")
            if namespace and cluster_name:
                locations.add((rule.cve_id, namespace, cluster_name))
    return sorted(locations)


async def load_approved_suppression_rules(
    app_db: AsyncSession,
) -> tuple[list[SuppressionRule], list[SuppressionRule]]:
    """(approved CVE rules, approved component rules)."""
    approved_cve_rules, approved_component_rules, _, _ = await _load_suppression_sets(app_db)
    return approved_cve_rules, approved_component_rules


def _compute_suppressed_cves(
    cve_rules: list[SuppressionRule],
    component_rules: list[SuppressionRule],
    component_version_map: dict[str, list[tuple[str, str]]],
    all_cve_ids: list[str],
    cve_namespace_map: dict[str, set[tuple[str, str]]] | None = None,
    user_namespaces: set[tuple[str, str]] | None = None,
) -> set[str]:
    """Return set of cve_ids that are suppressed by approved rules."""
    suppressed: set[str] = set()

    # Direct CVE rules (now scope-aware)
    if cve_rules:
        cve_rule_ids = {r.cve_id for r in cve_rules if r.cve_id}
        candidate_cves = cve_rule_ids & set(all_cve_ids)

        if cve_namespace_map is not None:
            for cve_id in candidate_cves:
                if _is_cve_suppressed_by_rules(cve_id, cve_rules, cve_namespace_map, user_namespaces):
                    suppressed.add(cve_id)
        else:
            # Fallback for cases without namespace context (backwards compat)
            suppressed |= candidate_cves

    # Component rules (unchanged — always global)
    if component_rules:
        for cve_id in all_cve_ids:
            if cve_id in suppressed:
                continue
            components = component_version_map.get(cve_id, [])
            for rule in component_rules:
                if _matches_component_rule(rule, components):
                    suppressed.add(cve_id)
                    break

    return suppressed


def compute_per_rule_matched_counts(
    rules: list[SuppressionRule],
    all_cve_ids: set[str],
    component_version_map: dict[str, list[tuple[str, str]]],
) -> dict[UUID, int]:
    """Return {rule.id: matched_cve_count} for each rule."""
    counts: dict[UUID, int] = {}
    for rule in rules:
        if rule.type == SuppressionType.cve:
            counts[rule.id] = 1 if rule.cve_id in all_cve_ids else 0
        elif rule.type == SuppressionType.component:
            count = 0
            for cve_id in all_cve_ids:
                components = component_version_map.get(cve_id, [])
                if _matches_component_rule(rule, components):
                    count += 1
            counts[rule.id] = count
    return counts


def _build_cve_item(
    c: dict,
    priorities: dict,
    acceptances: dict,
    component_map: dict[str, list[str]] | None = None,
    suppressed_cve_ids: set[str] | None = None,
    suppression_requested_cve_ids: set[str] | None = None,
    signals: ThreatSignals | None = None,
) -> CveListItem:
    p = priorities.get(c["cve_id"])
    a = acceptances.get(c["cve_id"])
    signal = signals.get(c["cve_id"]) if signals is not None else None
    return CveListItem(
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
        no_longer_affected=c.get("no_longer_affected", False),
        published_on=c.get("published_on"),
        fix_available_since=c.get("fix_available_since"),
        operating_system=c.get("operating_system"),
        origins=[VulnOrigin(name) for name in origin_names(c.get("origin_codes"))],
        component_names=_component_names(component_map, c["cve_id"]),
        has_priority=p is not None,
        priority_level=p.priority.value if p else None,
        priority_deadline=p.deadline if p else None,
        has_risk_acceptance=a is not None,
        risk_acceptance_status=a.status.value if a else None,
        risk_acceptance_id=str(a.id) if a else None,
        is_suppressed=c["cve_id"] in (suppressed_cve_ids or set()),
        suppression_requested=c["cve_id"] in (suppression_requested_cve_ids or set()),
        is_kev=signal.is_kev if signal else None,
        known_ransomware_campaign=signal.known_ransomware_campaign if signal else None,
    )


async def _load_suppression_sets(
    app_db: AsyncSession,
) -> tuple[
    list[SuppressionRule],
    list[SuppressionRule],
    list[SuppressionRule],
    list[SuppressionRule],
]:
    """Load approved and requested suppression rules.

    Returns:
        (approved_cve_rules, approved_component_rules, requested_cve_rules, requested_component_rules)
    """
    result = await app_db.execute(
        select(SuppressionRule).where(
            SuppressionRule.status.in_([SuppressionStatus.approved, SuppressionStatus.requested])
        )
    )
    rules = result.scalars().all()

    approved_cve_rules = [r for r in rules if r.type == SuppressionType.cve and r.status == SuppressionStatus.approved]
    approved_component_rules = [
        r for r in rules if r.type == SuppressionType.component and r.status == SuppressionStatus.approved
    ]
    requested_cve_rules = [
        r for r in rules if r.type == SuppressionType.cve and r.status == SuppressionStatus.requested
    ]
    requested_component_rules = [
        r for r in rules if r.type == SuppressionType.component and r.status == SuppressionStatus.requested
    ]

    return (
        approved_cve_rules,
        approved_component_rules,
        requested_cve_rules,
        requested_component_rules,
    )


async def compute_suppression_sets(
    app_db: AsyncSession,
    sx_db: AsyncSession,
    current_user: CurrentUser,
    cve_ids_all: list[str],
    ns_for_components: list[tuple[str, str]] | None,
) -> tuple[set[str], set[str]]:
    """Compute (approved_suppressed, requested_suppressed) CVE id sets for a user's view.

    A CVE id lands in a set when approved (or requested) suppression rules fully
    cover every (cluster, namespace) location where the CVE is visible to the user.
    Shared by the /cves list and the dashboard so both hide exactly the same CVEs.

    ``ns_for_components`` is the user's visible namespace list (``None`` = all
    namespaces for sec-team / wildcard users). When component or namespace-scoped
    rules require StackRox lookups but the caller passed ``None``, the concrete
    all-namespaces list is resolved lazily so suppression still matches the /cves
    list (which always passes a concrete list).
    """
    (
        approved_cve_rules,
        approved_component_rules,
        requested_cve_rules,
        requested_component_rules,
    ) = await _load_suppression_sets(app_db)

    has_component_rules = bool(approved_component_rules) or bool(requested_component_rules)
    has_scoped_cve_rules = any(
        (r.scope or {}).get("mode") == "namespace" for r in approved_cve_rules + requested_cve_rules
    )

    # The StackRox map queries need a concrete namespace list; resolve all
    # namespaces only when a rule type actually requires those lookups.
    map_ns = ns_for_components
    if (has_component_rules or has_scoped_cve_rules) and map_ns is None and current_user.can_see_all_namespaces:
        all_ns = await sx.list_namespaces(sx_db)
        map_ns = [(r["namespace"], r["cluster_name"]) for r in all_ns]

    component_version_map: dict[str, list[tuple[str, str]]] = {}
    if has_component_rules and cve_ids_all and map_ns:
        component_version_map = await sx.get_cve_component_version_map(sx_db, cve_ids_all, map_ns)

    cve_namespace_map: dict[str, set[tuple[str, str]]] | None = None
    if has_scoped_cve_rules and cve_ids_all:
        cve_rule_cve_ids = list({r.cve_id for r in approved_cve_rules + requested_cve_rules if r.cve_id})
        cve_namespace_map = await sx.get_cve_namespace_cluster_map(sx_db, cve_rule_cve_ids, map_ns)

    user_ns_set: set[tuple[str, str]] | None = None
    if not current_user.can_see_all_namespaces and current_user.has_namespaces:
        user_ns_set = {(cl, ns) for ns, cl in (ns_for_components or [])}

    suppressed_cve_ids = _compute_suppressed_cves(
        approved_cve_rules,
        approved_component_rules,
        component_version_map,
        cve_ids_all,
        cve_namespace_map,
        user_ns_set,
    )
    suppression_requested_cve_ids = _compute_suppressed_cves(
        requested_cve_rules,
        requested_component_rules,
        component_version_map,
        cve_ids_all,
        cve_namespace_map,
        user_ns_set,
    )
    return suppressed_cve_ids, suppression_requested_cve_ids


_REMEDIATION_TERMINAL_STATUSES = {
    RemediationStatus.resolved,
    RemediationStatus.verified,
    RemediationStatus.wont_fix,
}


async def compute_remediation_status(
    app_db: AsyncSession,
    sx_db: AsyncSession,
    cve_ids: list[str],
    ns_for_queries: list[tuple[str, str]] | None,
) -> dict[str, str]:
    """Return {cve_id: "unremediated" | "in_progress" | "remediated"} for the CVEs.

    Scoped to ``ns_for_queries`` (the user's visible namespaces; ``None`` = all).
    Coverage is per currently affected target (cluster, namespace, responsibility
    key, ADR 0013): the namespace team and each confirmed platform rule are separate
    targets of the same pair. A CVE is:
      - "in_progress" if any remediation matching a currently affected target is
        non-terminal (open/in_progress); this means started, not fully covered,
      - "remediated" only when every affected target has a terminal remediation,
      - "unremediated" otherwise (no remediation, remediations for targets that
        are no longer affected, or only partial terminal coverage).

    Without rules the pair query is used and rule-keyed remediations are ignored.
    When the rules cannot be read, no CVE is reported as "remediated".

    Shared by the /cves list and the dashboard so both classify CVEs identically.
    """
    if not cve_ids:
        return {}

    rem_result = await app_db.execute(select(Remediation).where(Remediation.cve_id.in_(cve_ids)))
    all_remediations = rem_result.scalars().all()

    rem_by_cve: dict[str, list[tuple[str, str, str, RemediationStatus]]] = {}
    for rem in all_remediations:
        rem_by_cve.setdefault(rem.cve_id, []).append(
            (rem.cluster_name, rem.namespace, rem.responsibility_key, rem.status)
        )

    # A CVE without remediations is "unremediated" whatever its affected targets
    # are, so StackRox is asked only about CVEs that have remediations.
    if not rem_by_cve:
        return dict.fromkeys(cve_ids, "unremediated")

    index = await rsp.load_rule_index(app_db)
    rules_unknown = index is None
    if rules_unknown:
        logger.warning("remediation_status_rules_unavailable", extra={"cve_count": len(rem_by_cve)})
        # Pair-level matching with every key; full coverage is never claimed below.
        pair_map = await sx.get_cve_namespace_cluster_map(sx_db, sorted(rem_by_cve), ns_for_queries or None)
        required_map = {cve_id: {(cl, ns, "*") for cl, ns in pairs} for cve_id, pairs in pair_map.items()}
    else:
        required_map = await rsp.affected_targets(sx_db, index, sorted(rem_by_cve), ns_for_queries or None)

    statuses: dict[str, str] = {}
    for cve_id in cve_ids:
        rems = rem_by_cve.get(cve_id, [])
        required = required_map.get(cve_id, set())

        if not rems or not required:
            statuses[cve_id] = "unremediated"
            continue

        # Only consider remediations that match currently affected targets
        present: dict[rsp.Target, RemediationStatus] = {}
        for cluster, ns, key, status in rems:
            target = (cluster, ns, "*" if rules_unknown else key)
            if target in required:
                present[target] = status

        if not present:
            statuses[cve_id] = "unremediated"
        elif any(s not in _REMEDIATION_TERMINAL_STATUSES for s in present.values()):
            statuses[cve_id] = "in_progress"
        elif present.keys() >= required:
            statuses[cve_id] = "in_progress" if rules_unknown else "remediated"
        else:
            # Some targets covered terminally, the rest have no remediation
            statuses[cve_id] = "unremediated"

    return statuses


async def _fixed_cve_items(
    app_db: AsyncSession,
    sx_db: AsyncSession,
    current_user: CurrentUser,
    existing_ids: set[str],
    priorities: dict,
    acceptances: dict,
    ns_for_components: list[tuple[str, str]],
    cluster: str | None,
    namespace: str | None,
    restrict_namespaces: list[tuple[str, str]] | None,
    signals: ThreatSignals | None,
) -> list[CveListItem]:
    candidates = (
        await fixed_remediation_cve_ids(app_db, current_user, cluster, namespace, restrict_pairs=restrict_namespaces)
        - existing_ids
    )
    if not candidates:
        return []
    # Membership ignores score thresholds: hidden findings are still affected.
    affected = await sx.get_cve_namespace_cluster_map(sx_db, sorted(candidates), ns_for_components or None)
    fixed_ids = sorted(cve_id for cve_id in candidates if not affected.get(cve_id))
    facts = await sx.get_cve_facts_bulk(sx_db, fixed_ids)
    items = [
        _build_cve_item(
            {
                **facts.get(cve_id, {}),
                "cve_id": cve_id,
                "affected_images": 0,
                "affected_deployments": 0,
                "first_seen": None,
                "fixable": False,
                "no_longer_affected": True,
            },
            priorities,
            acceptances,
            signals=signals,
        )
        for cve_id in fixed_ids
    ]
    logger.info("fixed_cves_added", extra={"user_id": current_user.id, "count": len(items)})
    return items


@dataclass(frozen=True)
class _FilteredCves:
    items: list[CveListItem]
    # Concrete (namespace, cluster) pairs of the resolved scope (empty if nothing is visible).
    scope_pairs: list[tuple[str, str]]
    component_names_loaded: bool


_NOTHING_VISIBLE = _FilteredCves(items=[], scope_pairs=[], component_names_loaded=True)


async def fetch_filtered_cves(
    current_user: CurrentUser,
    app_db: AsyncSession,
    sx_db: AsyncSession,
    *,
    include_responsibility: bool = False,
    include_component_names: bool = True,
    **filters: Any,
) -> list[CveListItem]:
    """Fetch, filter, and sort the full CVE list (pre-pagination).

    Returns the complete sorted list of CveListItem matching all filters (see
    ``_filter_cves`` for the filter keywords). Used by exports and by grouped views
    that only need the canonical membership.

    ``include_component_names=False`` skips the per-CVE component name lookup when
    the caller never reads ``component_names`` (grouped views). A ``component``
    filter still loads them, because it matches on them. The CVE set, order and all
    other fields are identical either way.
    """
    result = await _filter_cves(current_user, app_db, sx_db, load_component_names=include_component_names, **filters)
    if include_responsibility and result.items:
        await _apply_responsibility_labels(app_db, sx_db, result.items, result.scope_pairs)
    return result.items


async def fetch_filtered_cve_page(
    current_user: CurrentUser,
    app_db: AsyncSession,
    sx_db: AsyncSession,
    *,
    page: int,
    page_size: int,
    **filters: Any,
) -> tuple[list[CveListItem], int]:
    """One page of the /cves list plus the total match count.

    Membership, filters and order are computed over all candidates exactly as in
    ``fetch_filtered_cves``. Only the page-local enrichments (component names when
    no ``component`` filter needed them, responsibility labels) are resolved for
    the returned page, in the same scope, so every returned item is identical to
    the same item in the full list.
    """
    result = await _filter_cves(current_user, app_db, sx_db, load_component_names=False, **filters)
    start = (page - 1) * page_size
    page_items = result.items[start : start + page_size]
    if page_items and not result.component_names_loaded:
        component_map = await sx.get_cve_component_map(sx_db, [i.cve_id for i in page_items], result.scope_pairs)
        for item in page_items:
            item.component_names = _component_names(component_map, item.cve_id)
    if page_items:
        await _apply_responsibility_labels(app_db, sx_db, page_items, result.scope_pairs)
    return page_items, len(result.items)


def _component_names(component_map: dict[str, list[str]] | None, cve_id: str) -> list[str]:
    return sorted(set(component_map.get(cve_id, []))) if component_map else []


async def _filter_cves(
    current_user: CurrentUser,
    app_db: AsyncSession,
    sx_db: AsyncSession,
    *,
    load_component_names: bool,
    use_ui_snapshot: bool = False,
    search: str | None = None,
    severity: int | None = None,
    fixable: bool | None = None,
    prioritized_only: bool = False,
    sort_by: str = "severity",
    sort_desc: bool = True,
    cvss_min: float | None = None,
    epss_min: float | None = None,
    component: str | None = None,
    risk_status: str | None = None,
    cluster: str | None = None,
    namespace: str | None = None,
    age_min: int | None = None,
    age_max: int | None = None,
    deployment: str | None = None,
    show_suppressed: bool = False,
    remediation_status: str | None = None,
    show_remediated: bool = False,
    fix_overdue: bool = False,
    deployment_id: str | None = None,
    restrict_namespaces: list[tuple[str, str]] | None = None,
    ignore_thresholds: bool = False,
    origin: VulnOrigin | None = None,
    subscribed_only: bool = False,
    include_kev: bool = False,
    kev_only: bool = False,
    ransomware_only: bool = False,
    threat_signals: ThreatSignals | None = None,
) -> _FilteredCves:
    """Fetch, filter, and sort the full CVE list (pre-pagination).

    ``load_component_names`` resolves ``component_names`` for every candidate. A
    ``component`` filter always loads them; otherwise items keep an empty list and
    ``component_names_loaded`` is False.

    ``restrict_namespaces`` narrows the query to those (namespace, cluster) pairs,
    intersected with what the user may see. Callers that already know the
    relevant namespaces (e.g. one image) use it to avoid an org-wide scan.

    ``ignore_thresholds`` drops the global CVSS/EPSS floor for this request
    (see ``resolve_view_thresholds``).

    ``subscribed_only`` keeps only CVEs the user subscribed to. It never bypasses
    the thresholds (subscriptions are not always-show CVEs).

    ``include_kev`` is the explicit opt-in to RHACS threat signals. Only interactive
    views set it; the default keeps background callers (weekly team digest) on the
    old policy and never touches the signal cache. With the opt-in, one snapshot
    (``threat_signals`` or a freshly required one, else ``ApiError(503)``) drives
    the ``kev_only`` / ``ransomware_only`` filters (both must match; unknown never
    matches) and the ``is_kev`` / ``known_ransomware_campaign`` fields. KEV never
    bypasses the CVSS/EPSS floor or explicit ``cvss_min`` / ``epss_min`` filters.
    """
    if not include_kev and (kev_only or ransomware_only or threat_signals is not None):
        raise ValueError("kev_only, ransomware_only and threat_signals require include_kev=True")
    signals: ThreatSignals | None = None
    if include_kev:
        signals = threat_signals if threat_signals is not None else await require_threat_signals()

    settings = await _get_settings(app_db)
    min_cvss, min_epss = resolve_view_thresholds(current_user, settings, ignore_thresholds)

    has_scope = cluster is not None or namespace is not None

    prio_result = await app_db.execute(select(CvePriority))
    priorities = {p.cve_id: p for p in prio_result.scalars().all()}

    # Resolve the authorized scope first: risk acceptances only count where they
    # apply to it. ``ns_for_components`` is always concrete (even for an unscoped
    # all-namespace view); ``ra_pairs`` is None only for that unrestricted view.
    if restrict_namespaces is not None:
        if current_user.can_see_all_namespaces:
            allowed = restrict_namespaces
        else:
            if not current_user.has_namespaces:
                return _NOTHING_VISIBLE
            visible_ns = set(current_user.namespaces)
            allowed = [ns for ns in restrict_namespaces if ns in visible_ns]
        ns_for_components = narrow_namespaces(allowed, cluster, namespace)
        if not ns_for_components:
            return _NOTHING_VISIBLE
        ra_pairs: list[tuple[str, str]] | None = ns_for_components
    elif current_user.can_see_all_namespaces:
        all_ns = await sx.list_namespaces(sx_db)
        all_pairs = [(r["namespace"], r["cluster_name"]) for r in all_ns]
        if has_scope:
            ns_for_components = narrow_namespaces(all_pairs, cluster, namespace)
            ra_pairs = ns_for_components
        else:
            ns_for_components = all_pairs
            ra_pairs = None
    else:
        if not current_user.has_namespaces:
            return _NOTHING_VISIBLE
        ns_for_components = narrow_namespaces(current_user.namespaces, cluster, namespace)
        ra_pairs = ns_for_components

    acceptances = await load_applicable_acceptances(app_db, ra_pairs)
    always_show = threshold_bypass_ids(priorities.keys(), acceptances.keys())

    if ra_pairs is None:
        cves = await ui_snapshots.get_cached_cves(min_cvss, min_epss, always_show) if use_ui_snapshot else None
        if cves is None:
            cves = await sx.get_all_cves(sx_db, min_cvss, min_epss, always_show)
    else:
        cves = await sx.get_cves_for_namespaces(sx_db, ns_for_components, min_cvss, min_epss, always_show)

    cve_ids_all = [c["cve_id"] for c in cves]
    # The component filter matches on the names, so it always needs them for every candidate.
    component_names_loaded = load_component_names or bool(component)
    component_map: dict[str, list[str]] = {}
    if component_names_loaded and cve_ids_all:
        component_map = await sx.get_cve_component_map(sx_db, cve_ids_all, ns_for_components)

    # Load suppression rules and compute suppressed CVE sets (shared with dashboard)
    suppressed_cve_ids, suppression_requested_cve_ids = await compute_suppression_sets(
        app_db,
        sx_db,
        current_user,
        cve_ids_all,
        ns_for_components,
    )

    # Build items
    items = [
        _build_cve_item(
            c,
            priorities,
            acceptances,
            component_map,
            suppressed_cve_ids,
            suppression_requested_cve_ids,
            signals,
        )
        for c in cves
    ]

    # Filter out suppressed CVEs by default (unless show_suppressed is True)
    if not show_suppressed:
        items = [i for i in items if not i.is_suppressed]

    if show_remediated and remediation_status in (None, "remediated"):
        items.extend(
            await _fixed_cve_items(
                app_db,
                sx_db,
                current_user,
                set(cve_ids_all),
                priorities,
                acceptances,
                ns_for_components,
                cluster,
                namespace,
                restrict_namespaces,
                signals,
            )
        )

    if items:
        subscribed = await subscribed_cve_ids(app_db, current_user.id)
        for item in items:
            item.is_subscribed = item.cve_id in subscribed
    if subscribed_only:
        items = [i for i in items if i.is_subscribed]

    # Compute remediation_status for each CVE (shared with dashboard)
    if items:
        item_cve_ids = [i.cve_id for i in items]
        rem_statuses = await compute_remediation_status(app_db, sx_db, item_cve_ids, ns_for_components or None)
        for item in items:
            item.remediation_status = (
                "remediated" if item.no_longer_affected else rem_statuses.get(item.cve_id, "unremediated")
            )

        # Hide fully-resolved CVEs by default. An explicit remediation_status filter
        # (which already narrows the list) or the show_remediated toggle overrides this.
        if not show_remediated and remediation_status is None:
            items = [i for i in items if i.remediation_status != "remediated"]

        # Apply remediation_status filter
        if remediation_status:
            items = [i for i in items if i.remediation_status == remediation_status]

    await enrich_aliases(app_db, items)

    # Filter
    if search:
        items = [i for i in items if matches_cve_search(i.cve_id, i.aliases, search)]
    if severity is not None:
        items = [i for i in items if i.severity == severity]
    if fixable is not None:
        items = [i for i in items if i.fixable == fixable]
    if prioritized_only:
        items = [i for i in items if i.has_priority]
    if cvss_min is not None:
        items = [i for i in items if i.cvss >= cvss_min]
    if epss_min is not None:
        items = [i for i in items if i.epss_probability >= epss_min]
    if origin is not None:
        items = [i for i in items if origin in i.origins]
    if kev_only:
        items = [i for i in items if i.is_kev is True]
    if ransomware_only:
        items = [i for i in items if i.known_ransomware_campaign is True]
    if risk_status == "any":
        items = [i for i in items if i.has_risk_acceptance]
    elif risk_status in ("requested", "approved"):
        items = [i for i in items if i.risk_acceptance_status == risk_status]

    # Component filter — reuse the scoped component_map so matches respect the
    # cluster/namespace selection instead of the user's full visibility.
    if component and items:
        comp_lower = component.lower()
        items = [i for i in items if any(comp_lower in c.lower() for c in component_map.get(i.cve_id, []))]

    # Fix-overdue filter: fix has been available longer than configured threshold
    if fix_overdue:
        threshold_days = settings.fix_overdue_threshold_days if settings else 30
        cutoff = datetime.now(UTC) - timedelta(days=threshold_days)
        filtered = []
        for i in items:
            fa = i.fix_available_since
            if fa is None:
                continue
            fa_aware = fa if fa.tzinfo else fa.replace(tzinfo=UTC)
            if fa_aware <= cutoff:
                filtered.append(i)
        items = filtered

    # Age filter (days since first_seen)
    if age_min is not None or age_max is not None:
        now = datetime.now(UTC)

        def _age_days(item: CveListItem) -> int | None:
            if not item.first_seen:
                return None
            fs = item.first_seen if item.first_seen.tzinfo else item.first_seen.replace(tzinfo=UTC)
            return (now - fs).days

        filtered = []
        for i in items:
            days = _age_days(i)
            if days is None:
                continue
            if age_min is not None and days < age_min:
                continue
            if age_max is not None and days > age_max:
                continue
            filtered.append(i)
        items = filtered

    # Deployment filters (by name, or by the unique deployment ID)
    if (deployment or deployment_id) and items:
        if current_user.can_see_all_namespaces:
            all_ns = await sx.list_namespaces(sx_db)
            dep_ns: list[tuple[str, str]] = [(r["namespace"], r["cluster_name"]) for r in all_ns]
        else:
            dep_ns = current_user.namespaces
        dep_ns = narrow_namespaces(dep_ns, cluster, namespace)
        if deployment:
            dep_set = set(await sx.get_cve_ids_for_deployment(sx_db, deployment, dep_ns))
            items = [i for i in items if i.cve_id in dep_set]
        if deployment_id:
            dep_id_set = set(await sx.get_cve_ids_for_deployment_id(sx_db, deployment_id, dep_ns))
            items = [i for i in items if i.cve_id in dep_id_set]

    # Sort
    sort_key_map = {
        "severity": lambda x: x.severity.value,
        "cvss": lambda x: x.cvss,
        "epss_probability": lambda x: x.epss_probability,
        "affected_deployments": lambda x: x.affected_deployments,
        "first_seen": lambda x: x.first_seen.replace(tzinfo=None) if x.first_seen else datetime.min,
        "published_on": lambda x: x.published_on.replace(tzinfo=None) if x.published_on else datetime.min,
        "fix_available_since": lambda x: (
            x.fix_available_since.replace(tzinfo=None) if x.fix_available_since else datetime.min
        ),
    }
    key_fn = sort_key_map.get(sort_by, lambda x: x.severity.value)
    items.sort(key=key_fn, reverse=sort_desc)
    # Always keep prioritized CVEs at the top
    items.sort(key=lambda x: 0 if x.has_priority else 1)

    return _FilteredCves(items=items, scope_pairs=ns_for_components, component_names_loaded=component_names_loaded)


async def _apply_responsibility_labels(
    app_db: AsyncSession,
    sx_db: AsyncSession,
    items: list[CveListItem],
    ns_for_components: list[tuple[str, str]],
) -> None:
    """Label each CVE by who is affected in the visible scope (ADR 0013); never changes the set.

    One StackRox query for all items. CVEs no longer reported anywhere in the scope
    keep the namespace label. A failed rule read labels every CVE ``unknown``.
    """
    index = await rsp.load_rule_index(app_db)
    labels = await rsp.cve_labels(sx_db, index, [i.cve_id for i in items], ns_for_components or None)
    for item in items:
        item.responsibility = labels.get(item.cve_id, rsp.LABEL_NAMESPACE)
