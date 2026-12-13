from collections.abc import Mapping

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..effective_scores import effective_score_params
from ..vuln_origin import origin_filter_sql
from ._common import (
    CVE_ROWS_CTE,
    FIXED_BY_CANDIDATES_SQL,
    _namespace_filter,
    _row_with_fixed_by,
    scan_findings_cte,
    scan_images_cte,
)


async def get_ui_image_facts(session: AsyncSession) -> tuple[tuple[Mapping, ...], list[dict]]:
    # One statement keeps scan membership and findings consistent during Central writes.
    columns = """
        ic.cvebaseinfo_cve AS cve_id, ic.severity, ic.cvss,
        ic.cvebaseinfo_epss_epssprobability AS epss, ic.isfixable
    """
    sql = text(f"""
        WITH {scan_images_cte()}, {scan_findings_cte(columns)},
        scan_cves AS (
            SELECT is_v2, scan_id, cve_id,
                   MAX(COALESCE(ic.cvss::float8, 0)) AS cvss,
                   MAX(COALESCE(ic.epss::float8, 0)) AS epss,
                   BOOL_OR(COALESCE(ic.isfixable, false)) AS fixable,
                   BOOL_OR(ic.severity = 4) AS critical,
                   BOOL_OR(ic.severity = 3) AS high,
                   BOOL_OR(ic.severity = 2) AS medium,
                   BOOL_OR(ic.severity <= 1) AS low
            FROM scan_findings ic
            GROUP BY is_v2, scan_id, cve_id
        )
        SELECT is_v2, scan_id, cve_id, cvss, epss, fixable, critical, high, medium, low, NULL::json AS location
        FROM scan_cves
        UNION ALL
        SELECT NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, row_to_json(l)
        FROM scan_locations l WHERE l.image_id IS NOT NULL
    """)
    findings, locations = [], []
    result = await session.stream(sql, execution_options={"yield_per": 2048})
    try:
        async for row in result.mappings():
            if row["location"] is None:
                findings.append(row)
            else:
                locations.append(row["location"])
    finally:
        await result.close()
    return tuple(findings), locations


def _cve_search_pattern(search: str) -> str:
    # CVE searches are literal substrings, including names containing SQL wildcards.
    escaped = search.replace("/", "//").replace("%", "/%").replace("_", "/_")
    return f"%{escaped}%"


async def get_threshold_preview(
    session: AsyncSession,
    min_cvss: float,
    min_epss: float,
) -> dict:
    """Preview threshold impact using image_cves_v2 with deployment joins.

    Counts distinct CVEs visible via active deployments, consistent with
    how the dashboard and CVE list queries work.
    """
    sql_total = text(f"""
        WITH {CVE_ROWS_CTE}
        SELECT COUNT(DISTINCT ic.cvebaseinfo_cve)
        FROM deployments d
        JOIN cve_rows ic ON ic.deployments_id = d.id
        WHERE ic.cvebaseinfo_cve IS NOT NULL
    """)
    sql_visible = text(f"""
        WITH {CVE_ROWS_CTE}
        SELECT COUNT(*) FROM (
            SELECT ic.cvebaseinfo_cve
            FROM deployments d
            JOIN cve_rows ic ON ic.deployments_id = d.id
            WHERE ic.cvebaseinfo_cve IS NOT NULL
            GROUP BY ic.cvebaseinfo_cve
            HAVING
                MAX(COALESCE(ic.cvss, 0)) >= :min_cvss
                AND MAX(COALESCE(ic.cvebaseinfo_epss_epssprobability, 0)) >= :min_epss
        ) sub
    """)
    total = (await session.execute(sql_total, await effective_score_params())).scalar() or 0
    visible = (
        await session.execute(
            sql_visible, {"min_cvss": min_cvss, "min_epss": min_epss, **await effective_score_params()}
        )
    ).scalar() or 0
    return {
        "total_cves": total,
        "visible_cves": visible,
        "hidden_cves": total - visible,
    }


async def get_cves_grouped_by_image(
    session: AsyncSession,
    namespaces: list[tuple[str, str]] | None = None,
    min_cvss: float = 0.0,
    min_epss: float = 0.0,
    always_show_cve_ids: set[str] | None = None,
    *,
    search: str | None = None,
    alias_cve_ids: list[str] | None = None,
    severity: int | None = None,
    fixable: bool | None = None,
    cvss_min: float | None = None,
    epss_min: float | None = None,
    component: str | None = None,
    image_name: str | None = None,
    origin: str | None = None,
    allowed_cve_ids: list[str] | None = None,
) -> list[dict]:
    """Group CVEs by container image. Returns one row per image with CVE counts and severity breakdown.

    Each row includes: image_name, image_id, total_cves, critical/high/medium/low counts,
    max_cvss, max_epss, fixable_cves, affected_deployments, and the list of namespaces.

    ``allowed_cve_ids`` (the canonical ``fetch_filtered_cves`` set of the same scope)
    restricts membership; an empty list returns nothing, never everything.
    """
    if namespaces is not None and len(namespaces) == 0:
        return []
    if allowed_cve_ids is not None and not allowed_cve_ids:
        return []

    always_show = list(always_show_cve_ids or [])

    ns_params: dict = {}
    where_conditions: list[str] = []
    if namespaces:
        ns_fragment, ns_params = _namespace_filter(namespaces)
        where_conditions.append(ns_fragment)
    if allowed_cve_ids is not None:
        # A semi-join can hash the full candidate list once for the joined CVE rows.
        where_conditions.append("ic.cvebaseinfo_cve IN (SELECT unnest(CAST(:allowed_cve_ids AS text[])))")
        ns_params["allowed_cve_ids"] = list(allowed_cve_ids)
    where_clause = f"WHERE {' AND '.join(where_conditions)}" if where_conditions else ""

    cte_extra_joins = ""
    cte_extra_having = ""
    params: dict = {
        "min_cvss": min_cvss,
        "min_epss": min_epss,
        "always_show": always_show,
        **ns_params,
    }

    if search:
        cte_extra_having += (
            "\n                AND (ic.cvebaseinfo_cve ILIKE :search_pat ESCAPE '/'"
            " OR ic.cvebaseinfo_cve = ANY(:alias_cve_ids))"
        )
        params["alias_cve_ids"] = alias_cve_ids or []
        params["search_pat"] = _cve_search_pattern(search)
    if severity is not None:
        cte_extra_having += "\n                AND MAX(ic.severity) = :filter_severity"
        params["filter_severity"] = severity
    if fixable is True:
        cte_extra_having += "\n                AND BOOL_OR(COALESCE(ic.isfixable, false))"
    elif fixable is False:
        cte_extra_having += "\n                AND NOT BOOL_OR(COALESCE(ic.isfixable, false))"
    if cvss_min is not None and cvss_min > 0:
        cte_extra_having += "\n                AND MAX(COALESCE(ic.cvss, 0)) >= :user_cvss_min"
        params["user_cvss_min"] = cvss_min
    if epss_min is not None and epss_min > 0:
        cte_extra_having += (
            "\n                AND MAX(COALESCE(ic.cvebaseinfo_epss_epssprobability, 0)) >= :user_epss_min"
        )
        params["user_epss_min"] = epss_min
    if component:
        cte_extra_joins = "\n            LEFT JOIN image_component_v2 comp ON comp.id = ic.componentid"
        cte_extra_having += "\n                AND BOOL_OR(comp.name ILIKE :comp_pat)"
        params["comp_pat"] = f"%{component}%"
    if origin:
        # Same semantics as the /cves origin filter: at least one finding from that feed.
        origin_predicate, origin_params = origin_filter_sql(origin)
        cte_extra_having += f"\n                AND BOOL_OR({origin_predicate})"
        params.update(origin_params)

    # Apply the name filter after testing visibility across all scoped scans of the digest.
    outer_conditions: list[str] = []
    if namespaces:
        outer_conditions.append(ns_fragment)
    if image_name:
        outer_conditions.append("ic.image_name_fullname = :image_name_filter")
        params["image_name_filter"] = image_name
    outer_where = f"WHERE {' AND '.join(outer_conditions)}" if outer_conditions else ""

    sql = text(f"""
        WITH {CVE_ROWS_CTE},
        visible_cves AS (
            SELECT ic.cvebaseinfo_cve AS cve_id, ic.image_id
            FROM deployments d
            JOIN cve_rows ic ON ic.deployments_id = d.id{cte_extra_joins}
            {where_clause}
            GROUP BY ic.cvebaseinfo_cve, ic.image_id
            HAVING (
                (
                    MAX(COALESCE(ic.cvss, 0)) >= :min_cvss
                    AND MAX(COALESCE(ic.cvebaseinfo_epss_epssprobability, 0)) >= :min_epss
                )
                OR ic.cvebaseinfo_cve = ANY(:always_show)
            ){cte_extra_having}
        )
        SELECT
            ic.image_name_fullname              AS image_name,
            ic.image_id                         AS image_id,
            COUNT(DISTINCT vc.cve_id)           AS total_cves,
            COUNT(DISTINCT vc.cve_id) FILTER (WHERE ic.severity = 4) AS critical_cves,
            COUNT(DISTINCT vc.cve_id) FILTER (WHERE ic.severity = 3) AS high_cves,
            COUNT(DISTINCT vc.cve_id) FILTER (WHERE ic.severity = 2) AS medium_cves,
            COUNT(DISTINCT vc.cve_id) FILTER (WHERE ic.severity <= 1) AS low_cves,
            MAX(COALESCE(ic.cvss, 0))           AS max_cvss,
            MAX(COALESCE(ic.cvebaseinfo_epss_epssprobability, 0)) AS max_epss,
            COUNT(DISTINCT vc.cve_id) FILTER (WHERE COALESCE(ic.isfixable, false)) AS fixable_cves,
            COUNT(DISTINCT d.id)                AS affected_deployments,
            ARRAY_REMOVE(ARRAY_AGG(DISTINCT d.namespace COLLATE "C" ORDER BY d.namespace COLLATE "C"), NULL)
                AS namespaces,
            ARRAY_REMOVE(ARRAY_AGG(DISTINCT d.clustername COLLATE "C" ORDER BY d.clustername COLLATE "C"), NULL)
                AS clusters
        FROM visible_cves vc
        JOIN cve_rows ic ON ic.cvebaseinfo_cve = vc.cve_id
            AND ic.image_id = vc.image_id
        JOIN deployments d ON d.id = ic.deployments_id
        {outer_where}
        GROUP BY ic.image_name_fullname, ic.image_id
        ORDER BY total_cves DESC, ic.image_name_fullname COLLATE "C" NULLS LAST, ic.image_id COLLATE "C"
    """)
    result = await session.execute(sql, {**params, **await effective_score_params()})
    return [dict(row._mapping) for row in result]


async def get_cves_for_image(
    session: AsyncSession,
    image_id: str,
    namespaces: list[tuple[str, str]] | None = None,
    min_cvss: float = 0.0,
    min_epss: float = 0.0,
    always_show_cve_ids: set[str] | None = None,
    *,
    search: str | None = None,
    alias_cve_ids: list[str] | None = None,
    severity: int | None = None,
    fixable: bool | None = None,
    filter_cvss_min: float | None = None,
    filter_epss_min: float | None = None,
    component: str | None = None,
    origin: str | None = None,
    allowed_cve_ids: list[str] | None = None,
) -> list[dict]:
    """Get all visible CVEs for a specific image.

    ``allowed_cve_ids`` (the canonical ``fetch_filtered_cves`` set restricted to the
    image's namespaces) restricts membership; an empty list returns nothing.
    """
    if namespaces is not None and len(namespaces) == 0:
        return []
    if allowed_cve_ids is not None and not allowed_cve_ids:
        return []

    always_show = list(always_show_cve_ids or [])

    ns_params: dict = {}
    if namespaces:
        ns_fragment, ns_params = _namespace_filter(namespaces)
        where_clause = f"AND {ns_fragment}"
    else:
        where_clause = ""
    visible_conditions: list[str] = [ns_fragment] if namespaces else []
    if allowed_cve_ids is not None:
        visible_conditions.append("ic.cvebaseinfo_cve = ANY(:allowed_cve_ids)")
        ns_params["allowed_cve_ids"] = list(allowed_cve_ids)
    visible_where = f"WHERE {' AND '.join(visible_conditions)}" if visible_conditions else ""

    # Build HAVING filters for user-applied filters
    having_filters = []
    bind_params: dict = {
        "image_id": image_id,
        "min_cvss": min_cvss,
        "min_epss": min_epss,
        "always_show": always_show,
        **ns_params,
    }

    if search:
        having_filters.append(
            "(ic.cvebaseinfo_cve ILIKE :search ESCAPE '/' OR ic.cvebaseinfo_cve = ANY(:alias_cve_ids))"
        )
        bind_params["alias_cve_ids"] = alias_cve_ids or []
        bind_params["search"] = _cve_search_pattern(search)
    if severity is not None:
        having_filters.append("MAX(ic.severity) = :filter_severity")
        bind_params["filter_severity"] = severity
    if fixable is True:
        having_filters.append("BOOL_OR(COALESCE(ic.isfixable, false)) = true")
    elif fixable is False:
        having_filters.append("BOOL_OR(COALESCE(ic.isfixable, false)) = false")
    if filter_cvss_min is not None and filter_cvss_min > 0:
        having_filters.append("MAX(COALESCE(ic.cvss, 0)) >= :filter_cvss_min")
        bind_params["filter_cvss_min"] = filter_cvss_min
    if filter_epss_min is not None and filter_epss_min > 0:
        having_filters.append("MAX(COALESCE(ic.cvebaseinfo_epss_epssprobability, 0)) >= :filter_epss_min")
        bind_params["filter_epss_min"] = filter_epss_min
    if origin:
        origin_predicate, origin_params = origin_filter_sql(origin)
        having_filters.append(f"BOOL_OR({origin_predicate})")
        bind_params.update(origin_params)

    having_extra = ""
    if having_filters:
        having_extra = "AND " + " AND ".join(having_filters)

    # Component join
    component_join = ""
    component_having = ""
    if component:
        component_join = "LEFT JOIN image_component_v2 comp ON comp.id = ic.componentid"
        component_having = "AND BOOL_OR(comp.name ILIKE :component)"
        bind_params["component"] = f"%{component}%"

    sql = text(f"""
        WITH {CVE_ROWS_CTE},
        visible_cves AS (
            SELECT ic.cvebaseinfo_cve AS cve_id
            FROM deployments d
            JOIN cve_rows ic ON ic.deployments_id = d.id
            {visible_where}
            GROUP BY ic.cvebaseinfo_cve
            HAVING (
                (
                    MAX(COALESCE(ic.cvss, 0)) >= :min_cvss
                    AND MAX(COALESCE(ic.cvebaseinfo_epss_epssprobability, 0)) >= :min_epss
                )
                OR ic.cvebaseinfo_cve = ANY(:always_show)
            )
        )
        SELECT
            ic.cvebaseinfo_cve              AS cve_id,
            MAX(ic.severity)                AS severity,
            MAX(COALESCE(ic.cvss, 0))       AS cvss,
            MAX(COALESCE(ic.cvebaseinfo_epss_epssprobability, 0)) AS epss_probability,
            MAX(COALESCE(ic.impactscore, 0)) AS impact_score,
            MIN(ic.firstimageoccurrence)    AS first_seen,
            MIN(ic.cvebaseinfo_publishedon) AS published_on,
            MIN(ic.fixavailabletimestamp)   AS fix_available_since,
            COUNT(DISTINCT ic.deployments_id) AS affected_deployments,
            BOOL_OR(COALESCE(ic.isfixable, false)) AS fixable,
            {FIXED_BY_CANDIDATES_SQL}
        FROM visible_cves vc
        JOIN cve_rows ic ON ic.cvebaseinfo_cve = vc.cve_id
            AND ic.image_id = :image_id
        {component_join}
        JOIN deployments d ON d.id = ic.deployments_id
        WHERE 1=1 {where_clause}
        GROUP BY ic.cvebaseinfo_cve
        HAVING 1=1 {having_extra} {component_having}
        ORDER BY severity DESC, cvss DESC
    """)
    result = await session.execute(sql, {**bind_params, **await effective_score_params()})
    return [_row_with_fixed_by(row) for row in result]
