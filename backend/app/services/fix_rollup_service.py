"""Component fix roll-up: "upgrade component X from a to b, fixes N CVEs in M images".

Visibility is inherited, not re-implemented: the CVE set comes from
``fetch_filtered_cves`` (thresholds, always-show bypass, suppression, remediated
hiding, and every /cves filter), so the roll-up can never show a CVE that the
CVE list hides. StackRox is then only asked which components carry those CVEs,
restricted to the same namespaces.
"""

import logging
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from ..auth.middleware import CurrentUser
from ..routers._scope import narrow_namespaces
from ..schemas.cve import CveListItem, SeverityLevel
from ..schemas.fix_rollup import FixRollupCve, FixRollupImage, FixRollupItem, FixRollupResponse
from ..stackrox import queries as sx
from ..stackrox import ui_snapshots
from ..stackrox.queries.fix_rollup import get_component_page_facts
from .cve_filter_service import fetch_filtered_cves
from .version_compare import rank_versions

logger = logging.getLogger(__name__)

SORT_KEYS = (
    "fixable_cves",
    "total_cves",
    "max_epss",
    "max_cvss",
    "affected_images",
    "affected_deployments",
    "component_name",
)


@dataclass
class _ComponentSummary:
    component_name: str
    component_version: str
    operating_system: str
    total_cves: int = 0
    fixable_cves: int = 0
    prioritized_cves: int = 0
    max_epss: float = 0
    max_cvss: float = 0
    affected_images: int = 0
    affected_deployments: int = 0

    @property
    def key(self) -> tuple[str, str, str]:
        return self.component_name, self.component_version, self.operating_system


def _component_key(row) -> tuple[str, str, str]:
    return row["component_name"], row["component_version"], row["operating_system"]


@dataclass
class _ComponentAccumulator:
    component_name: str
    component_version: str
    operating_system: str
    cves: dict[str, FixRollupCve] = field(default_factory=dict)
    image_names: dict[str, str] = field(default_factory=dict)
    deployment_ids: set[str] = field(default_factory=set)
    namespaces: set[str] = field(default_factory=set)


async def resolve_scope_namespaces(
    current_user: CurrentUser,
    sx_db: AsyncSession,
    cluster: str | None,
    namespace: str | None,
) -> list[tuple[str, str]] | None:
    """Namespaces the query may touch. None means org-wide without a filter."""
    if current_user.can_see_all_namespaces:
        if cluster is None and namespace is None:
            return None
        all_ns = await sx.list_namespaces(sx_db)
        return narrow_namespaces([(r["namespace"], r["cluster_name"]) for r in all_ns], cluster, namespace)
    return narrow_namespaces(current_user.namespaces, cluster, namespace)


def aggregate_component_rows(rows: list[dict], visible: dict[str, CveListItem]) -> list[FixRollupItem]:
    """Merge per-(component, CVE) rows into one item per component version."""
    by_component: dict[tuple[str, str, str], _ComponentAccumulator] = {}
    for row in rows:
        cve = visible.get(row["cve_id"])
        if cve is None:
            continue
        key = _component_key(row)
        acc = by_component.get(key)
        if acc is None:
            acc = _ComponentAccumulator(*key)
            by_component[key] = acc
        best, candidates, _ = rank_versions(row["fixed_by_versions"] or [])
        acc.cves[cve.cve_id] = FixRollupCve(
            cve_id=cve.cve_id,
            aliases=cve.aliases,
            severity=cve.severity,
            cvss=cve.cvss,
            epss_probability=cve.epss_probability,
            fixable=bool(row["fixable"]),
            fixed_by=best,
            fix_candidates=candidates,
            has_priority=cve.has_priority,
            is_kev=cve.is_kev,
            known_ransomware_campaign=cve.known_ransomware_campaign,
        )
        # Pairs are sorted by (id, name), so the name kept per ID is deterministic.
        for image_id, image_name in row["image_pairs"] or []:
            if image_id:
                acc.image_names.setdefault(image_id, image_name or image_id)
        acc.deployment_ids.update(d for d in row["deployment_ids"] or [] if d)
        acc.namespaces.update(n for n in row["namespaces"] or [] if n)
    return [_to_item(acc) for acc in by_component.values()]


def _to_item(acc: _ComponentAccumulator) -> FixRollupItem:
    cves = sorted(acc.cves.values(), key=lambda c: (not c.has_priority, -c.severity.value, -c.epss_probability))
    fixable = [c for c in cves if c.fixable]
    target, fix_versions, uncertain = rank_versions([v for c in fixable for v in c.fix_candidates])
    return FixRollupItem(
        component_name=acc.component_name,
        component_version=acc.component_version,
        operating_system=acc.operating_system,
        target_version=target,
        fix_versions=fix_versions,
        target_uncertain=uncertain,
        total_cves=len(cves),
        fixable_cves=len(fixable),
        prioritized_cves=sum(1 for c in cves if c.has_priority),
        critical_cves=sum(1 for c in cves if c.severity == SeverityLevel.CRITICAL),
        max_severity=max((c.severity for c in cves), key=lambda s: s.value),
        max_cvss=max(c.cvss for c in cves),
        max_epss=max(c.epss_probability for c in cves),
        affected_images=len(acc.image_names),
        affected_deployments=len(acc.deployment_ids),
        namespaces=sorted(acc.namespaces),
        images=[
            FixRollupImage(image_id=i, image_name=n) for i, n in sorted(acc.image_names.items(), key=lambda x: x[1])
        ],
        cves=cves,
    )


def sort_items[T: (FixRollupItem, _ComponentSummary)](items: list[T], sort_by: str, sort_desc: bool) -> list[T]:
    """Components holding prioritized CVEs always come first (same rule as /cves)."""
    if sort_by not in SORT_KEYS:
        sort_by = "fixable_cves"
    # Stable multi-pass sort: tie-breakers first, primary key last.
    items = sorted(items, key=lambda i: (i.component_name, i.component_version, i.operating_system))
    items = sorted(items, key=lambda i: i.max_epss, reverse=True)
    items = sorted(items, key=lambda i: getattr(i, sort_by), reverse=sort_desc)
    return sorted(items, key=lambda i: i.prioritized_cves == 0)


async def _component_page(
    sx_db: AsyncSession,
    visible: dict[str, CveListItem],
    namespaces: list[tuple[str, str]] | None,
    *,
    image_id: str | None,
    deployment_name: str | None,
    deployment_id: str | None,
    fixable_only: bool,
    sort_by: str,
    sort_desc: bool,
    start: int,
    page_size: int,
    use_snapshot: bool,
) -> tuple[list[FixRollupItem], int, int]:
    scope = dict(image_id=image_id, deployment_name=deployment_name, deployment_id=deployment_id)
    snapshot = ui_snapshots.get_snapshot(ui_snapshots.COMPONENTS) if use_snapshot else None
    cve_ids = list(visible)
    rows = snapshot.rows if snapshot else await get_component_page_facts(sx_db, cve_ids, namespaces, **scope)
    summaries: dict[tuple[str, str, str], _ComponentSummary] = {}
    mapped = set()
    for row in rows:
        cve = visible.get(row["cve_id"])
        if cve is None:
            continue
        mapped.add(cve.cve_id)
        key = _component_key(row)
        if key not in summaries:
            summaries[key] = _ComponentSummary(*key, max_epss=cve.epss_probability, max_cvss=cve.cvss)
        summary = summaries[key]
        summary.total_cves += 1
        summary.fixable_cves += bool(row["fixable"])
        summary.prioritized_cves += cve.has_priority
        summary.max_epss = max(summary.max_epss, cve.epss_probability)
        summary.max_cvss = max(summary.max_cvss, cve.cvss)
    if fixable_only:
        summaries = {key: summary for key, summary in summaries.items() if summary.fixable_cves}
    if sort_by in ("affected_images", "affected_deployments") and summaries:
        counts = await get_component_page_facts(sx_db, cve_ids, namespaces, count_locations=True, **scope)
        for row in counts:
            summary = summaries.get(_component_key(row))
            if summary:
                summary.affected_images = row["affected_images"]
                summary.affected_deployments = row["affected_deployments"]
    ordered = sort_items(list(summaries.values()), sort_by, sort_desc)
    page_keys = [summary.key for summary in ordered[start : start + page_size]]
    details = (
        await get_component_page_facts(sx_db, cve_ids, namespaces, group_keys=page_keys, **scope) if page_keys else []
    )
    items = {
        (item.component_name, item.component_version, item.operating_system): item
        for item in aggregate_component_rows(details, visible)
    }
    if snapshot and (
        not snapshot.is_fresh
        or any(
            key not in items
            or items[key].total_cves != summaries[key].total_cves
            or items[key].fixable_cves != summaries[key].fixable_cves
            for key in page_keys
        )
    ):
        return await _component_page(
            sx_db,
            visible,
            namespaces,
            **scope,
            fixable_only=fixable_only,
            sort_by=sort_by,
            sort_desc=sort_desc,
            start=start,
            page_size=page_size,
            use_snapshot=False,
        )
    return [items[key] for key in page_keys if key in items], len(ordered), len(set(visible) - mapped)


async def build_fix_rollup(
    current_user: CurrentUser,
    app_db: AsyncSession,
    sx_db: AsyncSession,
    *,
    page: int,
    page_size: int,
    sort_by: str,
    sort_desc: bool,
    image_id: str | None,
    fixable_only: bool,
    filters: dict,
    use_ui_snapshot: bool = False,
) -> FixRollupResponse:
    """Build one page of the component roll-up.

    ``filters`` are passed unchanged to ``fetch_filtered_cves`` (the /cves filters,
    including the ``include_kev`` opt-in and ``kev_only`` / ``ransomware_only``), so
    nested CVEs carry the same threat-signal flags as the list.
    ``fixable_only`` drops components without any fixable CVE.
    """
    # For one image or deployment, compute visibility only in the namespaces
    # running it instead of the user's whole scope (org-wide for sec team).
    deployment_id = filters.get("deployment_id")
    restrict: list[tuple[str, str]] | None = None
    if image_id:
        restrict = await sx.get_image_namespaces(sx_db, image_id)
    elif deployment_id:
        restrict = await sx.get_deployment_namespaces(sx_db, deployment_id)
    use_group_snapshot = (
        use_ui_snapshot
        and current_user.can_see_all_namespaces
        and image_id is None
        and not fixable_only
        and filters.get("fixable") is None
        and not any(
            value is not None and value is not False and value != ""
            for key, value in filters.items()
            if key != "include_kev"
        )
    )
    if restrict == []:
        visible_items = []
    else:
        visible_items = await fetch_filtered_cves(
            current_user,
            app_db,
            sx_db,
            restrict_namespaces=restrict,
            include_component_names=False,
            **({"use_ui_snapshot": True} if use_group_snapshot else {}),
            **filters,
        )
    visible = {i.cve_id: i for i in visible_items}
    namespaces = await resolve_scope_namespaces(current_user, sx_db, filters.get("cluster"), filters.get("namespace"))

    start = (page - 1) * page_size
    if use_ui_snapshot:
        items, total, unmapped = await _component_page(
            sx_db,
            visible,
            namespaces,
            image_id=image_id,
            deployment_name=filters.get("deployment"),
            deployment_id=deployment_id,
            fixable_only=fixable_only,
            sort_by=sort_by,
            sort_desc=sort_desc,
            start=start,
            page_size=page_size,
            use_snapshot=use_group_snapshot and namespaces is None,
        )
    else:
        rows = await sx.get_component_cve_rows(
            sx_db,
            list(visible),
            namespaces,
            image_id=image_id,
            deployment_name=filters.get("deployment"),
            deployment_id=deployment_id,
        )
        items = aggregate_component_rows(rows, visible)
        if fixable_only:
            items = [i for i in items if i.fixable_cves > 0]
        items = sort_items(items, sort_by, sort_desc)
        total = len(items)
        items = items[start : start + page_size]
        unmapped = len(set(visible) - {row["cve_id"] for row in rows})
    # With image_id the visible set covers the image's namespaces, not only the
    # image, so "visible but not in any row" is not meaningful there.
    unmapped = 0 if image_id else unmapped
    logger.info(
        "fix_rollup_built",
        extra={
            "user_id": current_user.id,
            "visible_cves": len(visible),
            "components": total,
            "unmapped_cves": unmapped,
            "image_id": image_id,
            "deployment_id": deployment_id,
        },
    )
    return FixRollupResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        visible_cves=len(visible),
        unmapped_cves=unmapped,
    )
