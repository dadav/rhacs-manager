from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..effective_scores import effective_score_params
from ._common import (
    CVE_ROWS_CTE,
    EFFECTIVE_SCORES_CTE,
    VISIBILITY_HAVING,
    _namespace_filter,
)


async def get_severity_distribution(
    session: AsyncSession,
    namespaces: list[tuple[str, str]] | None = None,
    min_cvss: float = 0.0,
    min_epss: float = 0.0,
    always_show_cve_ids: set[str] | None = None,
    exclude_cve_ids: set[str] | None = None,
) -> list[dict]:
    if namespaces is not None and len(namespaces) == 0:
        return []

    always_show = list(always_show_cve_ids or [])
    exclude = list(exclude_cve_ids or [])

    ns_params: dict = {}
    if namespaces:
        ns_fragment, ns_params = _namespace_filter(namespaces)
        where_clause = f"WHERE {ns_fragment}"
    else:
        where_clause = ""

    sql = text(f"""
        WITH {CVE_ROWS_CTE},
        visible_cves AS (
            SELECT
                ic.cvebaseinfo_cve AS cve_id,
                MAX(ic.severity) AS severity
            FROM deployments d
            JOIN cve_rows ic ON ic.deployments_id = d.id
            {where_clause}
            GROUP BY ic.cvebaseinfo_cve
            {VISIBILITY_HAVING}
        )
        SELECT severity, COUNT(*) AS count
        FROM visible_cves
        GROUP BY severity
        ORDER BY severity
    """)
    result = await session.execute(
        sql,
        {
            "min_cvss": min_cvss,
            "min_epss": min_epss,
            "always_show": always_show,
            "exclude_cve_ids": exclude,
            **ns_params,
            **await effective_score_params(),
        },
    )
    return [dict(row._mapping) for row in result]


async def get_cves_per_namespace(
    session: AsyncSession,
    namespaces: list[tuple[str, str]] | None = None,
    min_cvss: float = 0.0,
    min_epss: float = 0.0,
    always_show_cve_ids: set[str] | None = None,
    exclude_cve_ids: set[str] | None = None,
) -> list[dict]:
    if namespaces is not None and len(namespaces) == 0:
        return []

    always_show = list(always_show_cve_ids or [])
    exclude = list(exclude_cve_ids or [])

    ns_params: dict = {}
    if namespaces:
        ns_fragment, ns_params = _namespace_filter(namespaces)
        where_clause = f"WHERE {ns_fragment}"
    else:
        where_clause = ""

    sql = text(f"""
        WITH {CVE_ROWS_CTE},
        visible_by_ns_cluster AS (
            SELECT
                d.namespace AS namespace,
                d.clustername AS cluster,
                ic.cvebaseinfo_cve AS cve_id,
                MAX(ic.severity) AS severity
            FROM deployments d
            JOIN cve_rows ic ON ic.deployments_id = d.id
            {where_clause}
            GROUP BY d.namespace, d.clustername, ic.cvebaseinfo_cve
            {VISIBILITY_HAVING}
        ),
        deduped AS (
            SELECT namespace, cve_id, MAX(severity) AS severity
            FROM visible_by_ns_cluster
            GROUP BY namespace, cve_id
        ),
        -- Grouped once and joined; a correlated subquery here rescans the
        -- materialized CTE once per namespace (measured 7 s for 190 namespaces).
        cluster_counts AS (
            SELECT namespace, COUNT(DISTINCT cluster) AS cluster_count
            FROM visible_by_ns_cluster
            GROUP BY namespace
        )
        SELECT
            d.namespace,
            COUNT(*) AS count,
            COUNT(*) FILTER (WHERE d.severity = 4) AS critical,
            COUNT(*) FILTER (WHERE d.severity = 3) AS important,
            COUNT(*) FILTER (WHERE d.severity = 2) AS moderate,
            COUNT(*) FILTER (WHERE d.severity = 1) AS low,
            COUNT(*) FILTER (WHERE d.severity = 0 OR d.severity IS NULL) AS unknown,
            MAX(cc.cluster_count) AS cluster_count
        FROM deduped d
        JOIN cluster_counts cc ON cc.namespace = d.namespace
        GROUP BY d.namespace
        ORDER BY count DESC, d.namespace COLLATE "C"
    """)
    result = await session.execute(
        sql,
        {
            "min_cvss": min_cvss,
            "min_epss": min_epss,
            "always_show": always_show,
            "exclude_cve_ids": exclude,
            **ns_params,
            **await effective_score_params(),
        },
    )
    return [dict(row._mapping) for row in result]


async def get_cves_by_namespace_detail(
    session: AsyncSession,
    namespaces: list[tuple[str, str]],
    min_cvss: float = 0.0,
    min_epss: float = 0.0,
    always_show_cve_ids: set[str] | None = None,
    *,
    cve_ids: list[str] | None = None,
) -> list[dict]:
    """CVEs grouped by (cve_id, namespace, cluster) — for escalation scheduler.

    Unlike get_cves_for_namespaces which aggregates across all namespaces,
    this returns one row per (cve_id, namespace, cluster) so escalations
    can be created with the actual namespace where the CVE exists.

    Suppression is NOT applied here: each row carries ``components``
    (``[[name, version], ...]``) so callers evaluate approved suppression rules
    per location (``escalation_candidate_rows``).

    ``cve_ids`` restricts the rows to those CVEs (None = no restriction). Each
    group is one (CVE, location), so the restriction never changes a returned row.
    """
    if not namespaces or (cve_ids is not None and not cve_ids):
        return []

    always_show = list(always_show_cve_ids or [])

    ns_fragment, ns_params = _namespace_filter(namespaces)
    cve_fragment = "AND ic.cvebaseinfo_cve = ANY(:cve_ids)" if cve_ids is not None else ""
    cve_params = {"cve_ids": list(cve_ids)} if cve_ids is not None else {}

    sql = text(f"""
        WITH {CVE_ROWS_CTE}
        SELECT
            ic.cvebaseinfo_cve              AS cve_id,
            d.namespace,
            d.clustername                   AS cluster_name,
            MAX(ic.severity)                AS severity,
            MAX(COALESCE(ic.cvebaseinfo_epss_epssprobability, 0)) AS epss_probability,
            MIN(ic.firstimageoccurrence)    AS first_seen,
            MIN(ic.fixavailabletimestamp)   AS fix_available_since,
            MAX(COALESCE(ic.cvss, 0))       AS cvss,
            COALESCE(
                ARRAY_AGG(DISTINCT ARRAY[comp.name, COALESCE(comp.version, '')])
                    FILTER (WHERE comp.name IS NOT NULL),
                ARRAY[]::text[][]
            )                               AS components
        FROM deployments d
        JOIN cve_rows ic ON ic.deployments_id = d.id
        LEFT JOIN image_component_v2 comp ON comp.id = ic.componentid
        WHERE {ns_fragment}
          {cve_fragment}
        GROUP BY ic.cvebaseinfo_cve, d.namespace, d.clustername
        HAVING (
            (
                MAX(COALESCE(ic.cvss, 0)) >= :min_cvss
                AND MAX(COALESCE(ic.cvebaseinfo_epss_epssprobability, 0)) >= :min_epss
            )
            OR ic.cvebaseinfo_cve = ANY(:always_show)
        )
    """)

    result = await session.execute(
        sql,
        {
            "min_cvss": min_cvss,
            "min_epss": min_epss,
            "always_show": always_show,
            **ns_params,
            **cve_params,
            **await effective_score_params(),
        },
    )
    return [dict(row._mapping) for row in result]


async def get_cve_escalation_inputs(
    session: AsyncSession,
    namespaces: list[tuple[str, str]] | None,
    min_cvss: float = 0.0,
    min_epss: float = 0.0,
    always_show_cve_ids: set[str] | None = None,
) -> list[dict]:
    """Per-CVE escalation inputs for the upcoming-escalation preview.

    Same row set as ``get_cves_for_namespaces`` (or ``get_all_cves`` when
    ``namespaces`` is None): identical scope, grouping and threshold HAVING, but
    only the columns the preview reads. Skips the component join, fix-version
    and count aggregates (measured 9.1 s -> 1.5 s org-wide on the local dump).
    An empty ``namespaces`` list returns nothing, never org-wide.
    """
    if namespaces is not None and not namespaces:
        return []

    always_show = list(always_show_cve_ids or [])
    ns_params: dict[str, str] = {}
    where_clause = ""
    if namespaces is not None:
        ns_fragment, ns_params = _namespace_filter(namespaces)
        where_clause = f"WHERE {ns_fragment}"

    sql = text(f"""
        WITH {CVE_ROWS_CTE}
        SELECT
            ic.cvebaseinfo_cve              AS cve_id,
            MAX(ic.severity)                AS severity,
            MAX(COALESCE(ic.cvebaseinfo_epss_epssprobability, 0)) AS epss_probability,
            MIN(ic.firstimageoccurrence)    AS first_seen,
            MIN(ic.fixavailabletimestamp)   AS fix_available_since
        FROM deployments d
        JOIN cve_rows ic ON ic.deployments_id = d.id
        {where_clause}
        GROUP BY ic.cvebaseinfo_cve
        HAVING (
            (
                MAX(COALESCE(ic.cvss, 0)) >= :min_cvss
                AND MAX(COALESCE(ic.cvebaseinfo_epss_epssprobability, 0)) >= :min_epss
            )
            OR ic.cvebaseinfo_cve = ANY(:always_show)
        )
    """)

    result = await session.execute(
        sql,
        {
            "min_cvss": min_cvss,
            "min_epss": min_epss,
            "always_show": always_show,
            **ns_params,
            **await effective_score_params(),
        },
    )
    return [dict(row._mapping) for row in result]


async def get_cve_trend(
    session: AsyncSession,
    namespaces: list[tuple[str, str]] | None = None,
    days: int = 90,
    min_cvss: float = 0.0,
    min_epss: float = 0.0,
    always_show_cve_ids: set[str] | None = None,
    exclude_cve_ids: set[str] | None = None,
) -> list[dict]:
    """CVE first-seen trend per day over the last N days, broken down by severity."""
    since = datetime.utcnow() - timedelta(days=days)

    if namespaces is not None and len(namespaces) == 0:
        return []

    always_show = list(always_show_cve_ids or [])
    exclude = list(exclude_cve_ids or [])

    ns_params: dict = {}
    if namespaces:
        ns_fragment, ns_params = _namespace_filter(namespaces)
        where_clause = f"AND {ns_fragment}"
    else:
        where_clause = ""

    sql = text(f"""
        WITH {CVE_ROWS_CTE},
        visible_cves AS (
            SELECT
                ic.cvebaseinfo_cve AS cve_id,
                MIN(ic.firstimageoccurrence) AS first_seen,
                MAX(ic.severity) AS severity
            FROM deployments d
            JOIN cve_rows ic ON ic.deployments_id = d.id
            WHERE ic.firstimageoccurrence >= :since
            {where_clause}
            GROUP BY ic.cvebaseinfo_cve
            {VISIBILITY_HAVING}
        )
        SELECT
            DATE(first_seen) AS date,
            COUNT(*) FILTER (WHERE severity = 4) AS critical,
            COUNT(*) FILTER (WHERE severity = 3) AS important,
            COUNT(*) FILTER (WHERE severity = 2) AS moderate,
            COUNT(*) FILTER (WHERE severity = 1) AS low
        FROM visible_cves
        GROUP BY DATE(first_seen)
        ORDER BY date
    """)
    result = await session.execute(
        sql,
        {
            "since": since,
            "min_cvss": min_cvss,
            "min_epss": min_epss,
            "always_show": always_show,
            "exclude_cve_ids": exclude,
            **ns_params,
            **await effective_score_params(),
        },
    )
    return [
        {
            "date": str(row.date),
            "critical": row.critical,
            "important": row.important,
            "moderate": row.moderate,
            "low": row.low,
        }
        for row in result
    ]


async def get_epss_risk_matrix(
    session: AsyncSession,
    namespaces: list[tuple[str, str]] | None = None,
    min_cvss: float = 0.0,
    min_epss: float = 0.0,
    always_show_cve_ids: set[str] | None = None,
    exclude_cve_ids: set[str] | None = None,
) -> list[dict]:
    """CVEs with cvss+epss for scatter plot. None namespaces = all."""
    if namespaces is not None and len(namespaces) == 0:
        return []

    always_show = list(always_show_cve_ids or [])
    exclude = list(exclude_cve_ids or [])

    ns_params: dict = {}
    if namespaces:
        ns_fragment, ns_params = _namespace_filter(namespaces)
        where_clause = f"WHERE {ns_fragment}"
    else:
        where_clause = ""

    sql = text(f"""
        WITH {CVE_ROWS_CTE}
        SELECT
            ic.cvebaseinfo_cve AS cve_id,
            MAX(COALESCE(ic.cvss, 0)) AS cvss,
            MAX(COALESCE(ic.cvebaseinfo_epss_epssprobability, 0)) AS epss,
            MAX(ic.severity) AS severity,
            BOOL_OR(COALESCE(ic.isfixable, false)) AS fixable
        FROM deployments d
        JOIN cve_rows ic ON ic.deployments_id = d.id
        {where_clause}
        GROUP BY ic.cvebaseinfo_cve
        {VISIBILITY_HAVING}
        ORDER BY severity DESC, cvss DESC, ic.cvebaseinfo_cve COLLATE "C"
    """)
    result = await session.execute(
        sql,
        {
            "min_cvss": min_cvss,
            "min_epss": min_epss,
            "always_show": always_show,
            "exclude_cve_ids": exclude,
            **ns_params,
            **await effective_score_params(),
        },
    )
    return [dict(row._mapping) for row in result]


async def get_cluster_heatmap(
    session: AsyncSession,
    namespaces: list[tuple[str, str]] | None = None,
    min_cvss: float = 0.0,
    min_epss: float = 0.0,
    always_show_cve_ids: set[str] | None = None,
    exclude_cve_ids: set[str] | None = None,
) -> list[dict]:
    """CVE counts per cluster per severity."""
    if namespaces is not None and len(namespaces) == 0:
        return []

    always_show = list(always_show_cve_ids or [])
    exclude = list(exclude_cve_ids or [])

    ns_params: dict = {}
    if namespaces:
        ns_fragment, ns_params = _namespace_filter(namespaces)
        where_clause = f"WHERE {ns_fragment}"
    else:
        where_clause = ""

    sql = text(f"""
        WITH {CVE_ROWS_CTE},
        -- cve_rows is read once: one row per (cluster, CVE) in scope. Reading it
        -- twice made PostgreSQL materialize all CVE rows on disk (~800 MB).
        -- Column names match cve_rows so VISIBILITY_HAVING applies unchanged;
        -- the MAX of per-cluster MAX values equals the MAX over the whole scope.
        scoped AS (
            SELECT
                d.clustername AS cluster,
                ic.cvebaseinfo_cve,
                MAX(ic.severity) AS severity,
                MAX(ic.cvss) AS cvss,
                MAX(ic.cvebaseinfo_epss_epssprobability) AS cvebaseinfo_epss_epssprobability
            FROM deployments d
            JOIN cve_rows ic ON ic.deployments_id = d.id
            {where_clause}
            GROUP BY d.clustername, ic.cvebaseinfo_cve
        ),
        visible_cves AS (
            SELECT
                ic.cvebaseinfo_cve AS cve_id,
                MAX(ic.severity) AS severity
            FROM scoped ic
            GROUP BY ic.cvebaseinfo_cve
            {VISIBILITY_HAVING}
        )
        SELECT
            s.cluster,
            vc.severity,
            COUNT(*) AS count
        FROM visible_cves vc
        JOIN scoped s ON s.cvebaseinfo_cve = vc.cve_id
        GROUP BY s.cluster, vc.severity
        ORDER BY s.cluster, vc.severity
    """)
    result = await session.execute(
        sql,
        {
            "min_cvss": min_cvss,
            "min_epss": min_epss,
            "always_show": always_show,
            "exclude_cve_ids": exclude,
            **ns_params,
            **await effective_score_params(),
        },
    )
    rows = [dict(row._mapping) for row in result]

    # Pivot into one row per cluster
    clusters: dict[str, dict] = {}
    for row in rows:
        c = row["cluster"]
        if c not in clusters:
            clusters[c] = {
                "cluster": c,
                "unknown": 0,
                "low": 0,
                "moderate": 0,
                "important": 0,
                "critical": 0,
                "total": 0,
            }
        severity_map = {
            0: "unknown",
            1: "low",
            2: "moderate",
            3: "important",
            4: "critical",
        }
        key = severity_map.get(row["severity"], "unknown")
        clusters[c][key] = row["count"]
        clusters[c]["total"] += row["count"]

    return list(clusters.values())


async def get_snapshot_counts(
    session: AsyncSession,
    min_cvss: float,
    min_epss: float,
    always_show_cve_ids: set[str],
    exclude_cve_ids: set[str],
    exclude_locations: list[tuple[str, str, str]] | None = None,
) -> list[dict]:
    """Per-(cluster, namespace, severity) CVE counts plus org-wide '*' rows.

    count_total excludes suppressed CVEs; count_visible additionally applies the
    global CVSS/EPSS thresholds with the always-show bypass. The '*'/'*' rows are
    deduplicated across namespaces (a CVE in several namespaces counts once).

    ``exclude_cve_ids`` are hidden everywhere. ``exclude_locations`` are
    (cve_id, namespace, cluster_name) triples hidden only in that location
    (namespace-scoped suppression rules); the CVE still counts elsewhere and in
    the org-wide rows while another location reports it.
    """
    always_show = list(always_show_cve_ids)
    exclude = list(exclude_cve_ids)
    locations = exclude_locations or []

    sql = text(f"""
        WITH {CVE_ROWS_CTE},
        per_ns_cve AS (
            SELECT d.clustername AS cluster_name,
                   d.namespace,
                   ic.cvebaseinfo_cve AS cve_id,
                   MAX(ic.severity) AS severity,
                   MAX(COALESCE(ic.cvss, 0)) AS cvss,
                   MAX(COALESCE(ic.cvebaseinfo_epss_epssprobability, 0)) AS epss
            FROM deployments d
            JOIN cve_rows ic ON ic.deployments_id = d.id
            WHERE NOT (ic.cvebaseinfo_cve = ANY(:exclude))
              AND NOT EXISTS (
                  SELECT 1
                  FROM unnest(
                      CAST(:exclude_loc_cves AS text[]),
                      CAST(:exclude_loc_namespaces AS text[]),
                      CAST(:exclude_loc_clusters AS text[])
                  ) AS loc(cve, namespace, cluster_name)
                  WHERE loc.cve = ic.cvebaseinfo_cve
                    AND loc.namespace = d.namespace
                    AND loc.cluster_name = d.clustername
              )
            GROUP BY d.clustername, d.namespace, ic.cvebaseinfo_cve
        ),
        per_ns AS (
            SELECT cluster_name, namespace, severity,
                   COUNT(*) AS count_total,
                   COUNT(*) FILTER (
                       WHERE (cvss >= :min_cvss AND epss >= :min_epss)
                          OR cve_id = ANY(:always_show)
                   ) AS count_visible
            FROM per_ns_cve
            GROUP BY cluster_name, namespace, severity
        ),
        org_cve AS (
            SELECT cve_id,
                   MAX(severity) AS severity,
                   MAX(cvss) AS cvss,
                   MAX(epss) AS epss
            FROM per_ns_cve
            GROUP BY cve_id
        ),
        org AS (
            SELECT '*' AS cluster_name, '*' AS namespace, severity,
                   COUNT(*) AS count_total,
                   COUNT(*) FILTER (
                       WHERE (cvss >= :min_cvss AND epss >= :min_epss)
                          OR cve_id = ANY(:always_show)
                   ) AS count_visible
            FROM org_cve
            GROUP BY severity
        )
        SELECT * FROM per_ns
        UNION ALL
        SELECT * FROM org
    """)
    result = await session.execute(
        sql,
        {
            "min_cvss": min_cvss,
            "min_epss": min_epss,
            "always_show": always_show,
            "exclude": exclude,
            "exclude_loc_cves": [loc[0] for loc in locations],
            "exclude_loc_namespaces": [loc[1] for loc in locations],
            "exclude_loc_clusters": [loc[2] for loc in locations],
            **await effective_score_params(),
        },
    )
    return [dict(row._mapping) for row in result]


async def get_cve_severity_and_first_seen(
    session: AsyncSession,
    cve_ids: list[str],
) -> dict[str, tuple[int, datetime | None]]:
    """{cve_id: (severity, first_seen)} for MTTR, across all rows of each CVE.

    Severity is the scope-independent CVE severity (EFFECTIVE_SCORES_CTE), falling
    back to the raw row MAX for CVEs without a map entry. first_seen is the
    earliest occurrence in any image.
    """
    if not cve_ids:
        return {}
    sql = text(f"""
        WITH {EFFECTIVE_SCORES_CTE}
        SELECT ic.cvebaseinfo_cve AS cve_id,
               COALESCE(MAX(es.severity), MAX(ic.severity)) AS severity,
               MIN(ic.firstimageoccurrence) AS first_seen
        FROM image_cves_v2 ic
        LEFT JOIN effective_scores es ON es.cve = ic.cvebaseinfo_cve
        WHERE ic.cvebaseinfo_cve = ANY(:cve_ids)
        GROUP BY ic.cvebaseinfo_cve
    """)
    result = await session.execute(sql, {"cve_ids": cve_ids, **await effective_score_params()})
    return {row.cve_id: (row.severity, row.first_seen) for row in result}
