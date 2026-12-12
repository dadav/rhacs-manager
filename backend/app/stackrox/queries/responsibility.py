"""Deployment inventory and per-occurrence rows for platform responsibility (ADR 0013).

Image repositories are derived in Python by ``responsibility_service.repository`` so
there is exactly one matching function; these queries only return raw image names.
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..effective_scores import effective_score_params
from ._common import CVE_ROWS_CTE, _namespace_filter

__all__ = [
    "INVENTORY_SEARCH_LIMIT",
    "get_cve_responsibility_rows",
    "get_deployment_inventory",
    "get_image_name_deployments",
    "get_repository_inventory_candidates",
    "search_deployment_inventory",
]

INVENTORY_SEARCH_LIMIT = 50


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _inventory_row(row) -> dict:
    return {
        "deployment_id": row.deployment_id,
        "deployment_name": row.deployment_name or "",
        "namespace": row.namespace,
        "cluster_name": row.cluster_name,
        "image_names": [name for name in (row.image_names or []) if name],
    }


async def search_deployment_inventory(session: AsyncSession, query: str | None) -> list[dict]:
    """Deployments (by id) with all container image names, including images without CVEs.

    ``query`` matches cluster, namespace, deployment name or image name (case-insensitive
    substring, bound as a parameter). Results are capped at ``INVENTORY_SEARCH_LIMIT``.
    """
    pattern = f"%{_escape_like(query.strip())}%" if query and query.strip() else None
    sql = text("""
        SELECT CAST(d.id AS text) AS deployment_id, d.name AS deployment_name,
               d.namespace, d.clustername AS cluster_name,
               ARRAY_AGG(DISTINCT dc.image_name_fullname) AS image_names
        FROM deployments d
        JOIN deployments_containers dc ON dc.deployments_id = d.id
        WHERE CAST(:pattern AS text) IS NULL
           OR d.clustername ILIKE :pattern
           OR d.namespace ILIKE :pattern
           OR d.name ILIKE :pattern
           OR CAST(d.id AS text) ILIKE :pattern
           OR EXISTS (
               SELECT 1 FROM deployments_containers dcs
               WHERE dcs.deployments_id = d.id AND dcs.image_name_fullname ILIKE :pattern
           )
        GROUP BY d.id, d.name, d.namespace, d.clustername
        ORDER BY d.clustername, d.namespace, d.name, d.id
        LIMIT :limit
    """)
    result = await session.execute(sql, {"pattern": pattern, "limit": INVENTORY_SEARCH_LIMIT})
    return [_inventory_row(row) for row in result]


async def get_deployment_inventory(session: AsyncSession, deployment_ids: list[str]) -> dict[str, dict]:
    """Current inventory entries keyed by deployment id; absent ids are missing from StackRox."""
    if not deployment_ids:
        return {}
    sql = text("""
        SELECT CAST(d.id AS text) AS deployment_id, d.name AS deployment_name,
               d.namespace, d.clustername AS cluster_name,
               ARRAY_AGG(DISTINCT dc.image_name_fullname) AS image_names
        FROM deployments d
        JOIN deployments_containers dc ON dc.deployments_id = d.id
        WHERE CAST(d.id AS text) = ANY(:deployment_ids)
        GROUP BY d.id, d.name, d.namespace, d.clustername
    """)
    result = await session.execute(sql, {"deployment_ids": list(deployment_ids)})
    return {row.deployment_id: _inventory_row(row) for row in result}


async def get_image_name_deployments(session: AsyncSession, query: str) -> dict[str, set[str]]:
    """Current container image names containing ``query`` (case-insensitive) with their deployment ids.

    Covers images without CVEs. The caller derives repositories and applies the exact
    repository filter.
    """
    sql = text("""
        SELECT dc.image_name_fullname AS image_name,
               ARRAY_AGG(DISTINCT CAST(d.id AS text)) AS deployment_ids
        FROM deployments d
        JOIN deployments_containers dc ON dc.deployments_id = d.id
        WHERE dc.image_name_fullname ILIKE :pattern
        GROUP BY dc.image_name_fullname
    """)
    result = await session.execute(sql, {"pattern": f"%{_escape_like(query.strip())}%"})
    return {row.image_name: set(row.deployment_ids or []) for row in result if row.image_name}


async def get_repository_inventory_candidates(session: AsyncSession, repository: str) -> list[dict]:
    """All deployments with a container image name starting with ``repository``, no limit.

    Each entry carries all image names of the deployment. The prefix also matches
    longer repositories (``grafana`` vs ``grafana-agent``); the caller keeps only
    deployments whose derived repositories contain ``repository`` exactly.
    """
    sql = text("""
        SELECT CAST(d.id AS text) AS deployment_id, d.name AS deployment_name,
               d.namespace, d.clustername AS cluster_name,
               ARRAY_AGG(DISTINCT dc.image_name_fullname) AS image_names
        FROM deployments d
        JOIN deployments_containers dc ON dc.deployments_id = d.id
        WHERE EXISTS (
            SELECT 1 FROM deployments_containers dcs
            WHERE dcs.deployments_id = d.id AND dcs.image_name_fullname LIKE :pattern
        )
        GROUP BY d.id, d.name, d.namespace, d.clustername
        ORDER BY d.clustername, d.namespace, d.name, d.id
    """)
    result = await session.execute(sql, {"pattern": f"{_escape_like(repository)}%"})
    return [_inventory_row(row) for row in result]


async def get_cve_responsibility_rows(
    session: AsyncSession,
    cve_ids: list[str],
    namespaces: list[tuple[str, str]] | None,
    deployment_ids: list[str],
) -> list[dict]:
    """Distinct current CVE occurrences for responsibility matching.

    ``namespaces`` is a list of (namespace, cluster) pairs, ``None`` = all. Occurrences in
    deployments listed in ``deployment_ids`` (deployments with a rule) keep their
    deployment id and image name; all other occurrences collapse to one row per
    (cve, cluster, namespace) with NULL deployment id and image, which never matches a
    rule. This keeps the row count near the pair map instead of one row per deployment.
    """
    if not cve_ids:
        return []
    if namespaces is not None and not namespaces:
        return []
    ns_params: dict = {}
    ns_filter = ""
    if namespaces:
        ns_fragment, ns_params = _namespace_filter(namespaces)
        ns_filter = f"AND {ns_fragment}"
    sql = text(f"""
        WITH {CVE_ROWS_CTE}
        SELECT DISTINCT ic.cvebaseinfo_cve AS cve_id, d.clustername AS cluster_name, d.namespace,
               CASE WHEN CAST(d.id AS text) = ANY(:rule_deployment_ids) THEN CAST(d.id AS text) END
                   AS deployment_id,
               CASE WHEN CAST(d.id AS text) = ANY(:rule_deployment_ids) THEN ic.image_name_fullname END
                   AS image_name
        FROM deployments d
        JOIN cve_rows ic ON ic.deployments_id = d.id
        WHERE ic.cvebaseinfo_cve = ANY(:cve_ids)
          {ns_filter}
    """)
    params = {
        "cve_ids": list(cve_ids),
        "rule_deployment_ids": list(deployment_ids),
        **ns_params,
        **await effective_score_params(),
    }
    result = await session.execute(sql, params)
    return [dict(row._mapping) for row in result]
