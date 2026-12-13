from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..component_source import OS_SOURCE_CODE, embedded_in, source_name
from ..effective_scores import effective_score_params, feed_score
from ._common import (
    CVE_ROWS_CTE,
    EFFECTIVE_THRESHOLD_PRUNE,
    FIXED_BY_CANDIDATES_SQL,
    ORIGINS_SQL,
    RAW_CVE_ROWS_CTE,
    _namespace_filter,
    _row_with_fixed_by,
)


async def get_cves_for_namespaces(
    session: AsyncSession,
    namespaces: list[tuple[str, str]],  # (namespace, cluster_name)
    min_cvss: float = 0.0,
    min_epss: float = 0.0,
    always_show_cve_ids: set[str] | None = None,
    *,
    include_age_origin: bool = False,
) -> list[dict]:
    """Core CVE query: returns CVEs visible in the given namespaces."""
    if not namespaces:
        return []

    always_show = list(always_show_cve_ids or [])

    ns_fragment, ns_params = _namespace_filter(namespaces)

    sql = text(f"""
        WITH {CVE_ROWS_CTE}
        SELECT
            ic.cvebaseinfo_cve              AS cve_id,
            MAX(ic.severity)                AS severity,
            MAX(COALESCE(ic.cvss, 0))       AS cvss,
            MAX(COALESCE(ic.cvebaseinfo_epss_epssprobability, 0)) AS epss_probability,
            MAX(COALESCE(ic.impactscore, 0)) AS impact_score,
            NULLIF(MAX(COALESCE(comp.operatingsystem, '')), '') AS operating_system,
            MIN(ic.firstimageoccurrence)    AS first_seen,
            {_cve_age_column(include_age_origin)}
            MIN(ic.cvebaseinfo_publishedon) AS published_on,
            MIN(ic.fixavailabletimestamp)   AS fix_available_since,
            COUNT(DISTINCT ic.image_id)     AS affected_images,
            COUNT(DISTINCT ic.deployments_id) AS affected_deployments,
            BOOL_OR(COALESCE(ic.isfixable, false)) AS fixable,
            {FIXED_BY_CANDIDATES_SQL},
            {ORIGINS_SQL}
        FROM deployments d
        JOIN cve_rows ic ON ic.deployments_id = d.id
        LEFT JOIN image_component_v2 comp ON comp.id = ic.componentid
        WHERE {ns_fragment}
        GROUP BY ic.cvebaseinfo_cve
        HAVING (
            (
                MAX(COALESCE(ic.cvss, 0)) >= :min_cvss
                AND MAX(COALESCE(ic.cvebaseinfo_epss_epssprobability, 0)) >= :min_epss
            )
            OR ic.cvebaseinfo_cve = ANY(:always_show)
        )
        ORDER BY severity DESC, cvss DESC, ic.cvebaseinfo_cve COLLATE "C"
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
    return [_row_with_fixed_by(row) for row in result]


async def get_cve_detail(
    session: AsyncSession,
    cve_id: str,
    namespaces: list[tuple[str, str]],
) -> dict | None:
    if not namespaces:
        return None

    ns_fragment, ns_params = _namespace_filter(namespaces)

    sql = text(f"""
        WITH {CVE_ROWS_CTE}
        SELECT
            ic.cvebaseinfo_cve              AS cve_id,
            MAX(ic.severity)                AS severity,
            MAX(COALESCE(ic.cvss, 0))       AS cvss,
            MAX(COALESCE(ic.cvebaseinfo_epss_epssprobability, 0)) AS epss_probability,
            MAX(COALESCE(ic.impactscore, 0)) AS impact_score,
            NULLIF(MAX(COALESCE(comp.operatingsystem, '')), '') AS operating_system,
            MIN(ic.firstimageoccurrence)    AS first_seen,
            MIN(ic.cvebaseinfo_publishedon) AS published_on,
            MIN(ic.fixavailabletimestamp)   AS fix_available_since,
            COUNT(DISTINCT ic.image_id)     AS affected_images,
            COUNT(DISTINCT ic.deployments_id) AS affected_deployments,
            BOOL_OR(COALESCE(ic.isfixable, false)) AS fixable,
            {FIXED_BY_CANDIDATES_SQL},
            {ORIGINS_SQL}
        FROM deployments d
        JOIN cve_rows ic ON ic.deployments_id = d.id
        LEFT JOIN image_component_v2 comp ON comp.id = ic.componentid
        WHERE {ns_fragment}
          AND ic.cvebaseinfo_cve = :cve_id
        GROUP BY ic.cvebaseinfo_cve
    """)

    result = await session.execute(sql, {"cve_id": cve_id, **ns_params, **await effective_score_params()})
    row = result.fetchone()
    return _row_with_fixed_by(row) if row else None


async def get_affected_deployments(
    session: AsyncSession,
    cve_id: str,
    namespaces: list[tuple[str, str]],
) -> list[dict]:
    if not namespaces:
        return []

    ns_fragment, ns_params = _namespace_filter(namespaces)

    sql = text(f"""
        WITH {CVE_ROWS_CTE}
        SELECT
            d.id            AS deployment_id,
            d.name          AS deployment_name,
            d.namespace,
            d.clustername   AS cluster_name,
            ic.image_name_fullname AS image_name,
            ic.image_id     AS image_id,
            MIN(ic.firstimageoccurrence) AS first_seen
        FROM deployments d
        JOIN cve_rows ic ON ic.deployments_id = d.id
        WHERE {ns_fragment}
          AND ic.cvebaseinfo_cve = :cve_id
        GROUP BY d.id, d.name, d.namespace, d.clustername, ic.image_name_fullname, ic.image_id
        ORDER BY d.namespace, d.name
    """)
    result = await session.execute(sql, {"cve_id": cve_id, **ns_params, **await effective_score_params()})
    return [dict(row._mapping) for row in result]


async def get_deployment_cve_findings(
    session: AsyncSession,
    cve_id: str,
    deployment_id: str,
    namespaces: list[tuple[str, str]],
) -> list[dict]:
    """Per (image, component) findings of one CVE in exactly one visible deployment.

    Rows from several feeds collapse into one row per image and component
    (fixability OR-ed, fix version picked version-aware). Scores are the
    scope-independent effective values from CVE_ROWS_CTE. An empty result means
    the deployment is not visible in ``namespaces`` or no longer affected.
    """
    if not namespaces:
        return []

    ns_fragment, ns_params = _namespace_filter(namespaces)

    sql = text(f"""
        WITH {CVE_ROWS_CTE}
        SELECT
            d.id::text                      AS deployment_id,
            d.name                          AS deployment_name,
            d.namespace,
            d.clustername                   AS cluster_name,
            ic.image_id                     AS image_id,
            ic.image_name_fullname          AS image_name,
            comp.name                       AS component_name,
            comp.version                    AS component_version,
            BOOL_OR(COALESCE(ic.isfixable, false)) AS fixable,
            MAX(ic.severity)                AS severity,
            MAX(COALESCE(ic.cvss, 0))       AS cvss,
            MAX(COALESCE(ic.cvebaseinfo_epss_epssprobability, 0)) AS epss_probability,
            {FIXED_BY_CANDIDATES_SQL}
        FROM deployments d
        JOIN cve_rows ic ON ic.deployments_id = d.id
        LEFT JOIN image_component_v2 comp ON comp.id = ic.componentid
        WHERE {ns_fragment}
          AND d.id = CAST(:deployment_id AS uuid)
          AND ic.cvebaseinfo_cve = :cve_id
        GROUP BY d.id, d.name, d.namespace, d.clustername, ic.image_id, ic.image_name_fullname,
                 comp.name, comp.version
        ORDER BY ic.image_name_fullname, ic.image_id, comp.name, comp.version
    """)
    result = await session.execute(
        sql,
        {"cve_id": cve_id, "deployment_id": deployment_id, **ns_params, **await effective_score_params()},
    )
    return [_row_with_fixed_by(row) for row in result]


async def _fetch_affected_components(
    session: AsyncSession,
    cve_id: str,
    namespaces: list[tuple[str, str]],
    *,
    include_origin: bool,
) -> list[dict]:
    """Single source for both component queries; ``include_origin`` adds ``origin_code``.

    With origin, a component reported by two feeds yields two rows (the DISTINCT then
    differs by feed); without it they collapse into one.
    """
    if not namespaces:
        return []

    ns_fragment, ns_params = _namespace_filter(namespaces)
    origin_column = ",\n            ic.origin       AS origin_code" if include_origin else ""
    origin_order = ", ic.origin" if include_origin else ""

    sql = text(f"""
        WITH {CVE_ROWS_CTE}
        SELECT DISTINCT
            comp.name       AS component_name,
            comp.version    AS component_version,
            COALESCE(ic.isfixable, false) AS fixable,
            ic.fixedby      AS fixed_by{origin_column}
        FROM deployments d
        JOIN cve_rows ic ON ic.deployments_id = d.id
        JOIN image_component_v2 comp ON comp.id = ic.componentid
        WHERE {ns_fragment}
          AND ic.cvebaseinfo_cve = :cve_id
          AND comp.name IS NOT NULL
        ORDER BY comp.name, comp.version{origin_order}
    """)
    result = await session.execute(sql, {"cve_id": cve_id, **ns_params, **await effective_score_params()})
    return [dict(row._mapping) for row in result]


async def get_affected_components(
    session: AsyncSession,
    cve_id: str,
    namespaces: list[tuple[str, str]],
) -> list[dict]:
    """Feed-agnostic component rows (used by PDF/Excel exports so rows stay deduplicated)."""
    return await _fetch_affected_components(session, cve_id, namespaces, include_origin=False)


async def get_affected_components_with_origin(
    session: AsyncSession,
    cve_id: str,
    namespaces: list[tuple[str, str]],
) -> list[dict]:
    """Like get_affected_components, plus the feed (``origin_code``) per row, for CVE detail."""
    return await _fetch_affected_components(session, cve_id, namespaces, include_origin=True)


async def get_cve_component_placements(
    session: AsyncSession,
    cve_id: str,
    namespaces: list[tuple[str, str]],
) -> list[dict]:
    """Visible image/component paths, with related CVEs only for non-OS files.

    Two statements on purpose: a CTE referenced twice is materialized by
    PostgreSQL, which turns ``cve_rows`` into a full scan (seconds instead of ms).
    """
    if not namespaces:
        return []
    ns_fragment, ns_params = _namespace_filter(namespaces)
    score_params = await effective_score_params()
    sql = text(f"""
        WITH {CVE_ROWS_CTE}
        SELECT ic.image_name_fullname AS image_name, ic.image_id,
               comp.name AS component_name, comp.version AS component_version,
               comp.location, comp.source AS source_code,
               MIN(ic.deployments_id::text) AS probe_deployment_id,
               BOOL_OR(COALESCE(ic.isfixable, false)) AS fixable,
               {FIXED_BY_CANDIDATES_SQL}
        FROM deployments d
        JOIN cve_rows ic ON ic.deployments_id = d.id
        JOIN image_component_v2 comp ON comp.id = ic.componentid
        WHERE {ns_fragment} AND ic.cvebaseinfo_cve = :cve_id
          AND comp.name IS NOT NULL
        GROUP BY ic.image_name_fullname, ic.image_id, comp.name, comp.version, comp.location, comp.source
        ORDER BY ic.image_name_fullname, ic.image_id, comp.name, comp.version, comp.location, comp.source
    """)
    result = await session.execute(sql, {"cve_id": cve_id, **ns_params, **score_params})
    rows = [_row_with_fixed_by(row) for row in result]

    # One deployment per image is enough: the image content is the same everywhere.
    file_rows = [r for r in rows if r["source_code"] != OS_SOURCE_CODE and (r["location"] or "").strip()]
    counts: dict[tuple[str, str], int] = {}
    if file_rows:
        counts_sql = text(f"""
            WITH {CVE_ROWS_CTE}
            SELECT ic.image_id, comp.location, COUNT(DISTINCT ic.cvebaseinfo_cve) AS cves_at_location
            FROM cve_rows ic
            JOIN image_component_v2 comp ON comp.id = ic.componentid
            WHERE ic.deployments_id = ANY(CAST(:probe_deployment_ids AS uuid[]))
              AND comp.location = ANY(:locations)
              AND comp.source <> :os_source
            GROUP BY ic.image_id, comp.location
        """)
        counts_result = await session.execute(
            counts_sql,
            {
                "probe_deployment_ids": sorted({r["probe_deployment_id"] for r in file_rows}),
                "locations": sorted({r["location"] for r in file_rows}),
                "os_source": OS_SOURCE_CODE,
                **score_params,
            },
        )
        counts = {(row.image_id, row.location): row.cves_at_location for row in counts_result}

    placements = []
    for placement in rows:
        placement.pop("probe_deployment_id")
        code = placement.pop("source_code")
        is_file = code != OS_SOURCE_CODE
        placement["source"] = source_name(code)
        placement["cves_at_location"] = counts.get((placement["image_id"], placement["location"])) if is_file else None
        placement["embedded_in"] = embedded_in(placement["component_name"], placement["location"]) if is_file else None
        placements.append(placement)
    return placements


async def get_cve_origin_ratings(
    session: AsyncSession,
    cve_id: str,
    namespaces: list[tuple[str, str]],
) -> list[dict]:
    """Severity/CVSS per vulnerability feed for one CVE in the given namespaces.

    The scoped rows decide which feeds are listed and the component counts. The
    ratings come from the scope-independent per-feed scores (``feed_score``), so
    they match the CVE-level score. Feeds without one (the NULL group of rows
    scanned before ACS 4.11.6, or before the first score load) keep the raw
    per-image values from ``cve_rows_raw``.
    """
    if not namespaces:
        return []

    ns_fragment, ns_params = _namespace_filter(namespaces)

    sql = text(f"""
        WITH {CVE_ROWS_CTE}
        SELECT
            ic.origin                       AS origin_code,
            MAX(ic.severity)                AS severity,
            MAX(COALESCE(ic.cvss, 0))       AS cvss,
            COUNT(DISTINCT ic.componentid)  AS components
        FROM deployments d
        JOIN cve_rows_raw ic ON ic.deployments_id = d.id
        WHERE {ns_fragment}
          AND ic.cvebaseinfo_cve = :cve_id
        GROUP BY ic.origin
    """)
    result = await session.execute(sql, {"cve_id": cve_id, **ns_params, **await effective_score_params()})
    ratings = []
    for row in result:
        rating = dict(row._mapping)
        score = feed_score(cve_id, rating["origin_code"])
        if score is not None:
            rating["severity"] = score.severity
            rating["cvss"] = score.cvss
        ratings.append(rating)
    # Same order the SQL used to apply: severity, cvss descending; NULL feed last on ties.
    ratings.sort(
        key=lambda r: (
            -(r["severity"] or 0),
            -float(r["cvss"] or 0),
            r["origin_code"] is None,
            r["origin_code"] or 0,
        )
    )
    return ratings


async def get_cve_facts_bulk(session: AsyncSession, cve_ids: list[str]) -> dict[str, dict]:
    """Org-wide CVE facts without locations, using freshest per-feed scores.

    Read image_cves_v2 directly so images no longer deployed still count.
    """
    if not cve_ids:
        return {}
    sql = text("""
        SELECT
            ic.cvebaseinfo_cve              AS cve_id,
            ic.origin                      AS origin_code,
            MAX(ic.severity)                AS severity,
            MAX(COALESCE(ic.cvss, 0))        AS cvss,
            MAX(COALESCE(ic.cvebaseinfo_epss_epssprobability, 0)) AS epss_probability,
            MAX(COALESCE(ic.impactscore, 0)) AS impact_score,
            MIN(ic.cvebaseinfo_publishedon) AS published_on
        FROM image_cves_v2 ic
        WHERE ic.cvebaseinfo_cve = ANY(:cve_ids)
        GROUP BY ic.cvebaseinfo_cve, ic.origin
    """)
    result = await session.execute(sql, {"cve_ids": cve_ids})
    facts: dict[str, dict] = {}
    for result_row in result:
        row = result_row._mapping
        cve_id = row["cve_id"]
        item = facts.setdefault(
            cve_id,
            {
                "cve_id": cve_id,
                "severity": 0,
                "cvss": 0.0,
                "epss_probability": 0.0,
                "impact_score": 0.0,
                "published_on": None,
            },
        )
        score = feed_score(cve_id, row["origin_code"])
        item["severity"] = max(item["severity"], score.severity if score else row["severity"] or 0)
        item["cvss"] = max(item["cvss"], score.cvss if score else float(row["cvss"] or 0))
        item["epss_probability"] = max(
            item["epss_probability"], score.epss if score else float(row["epss_probability"] or 0)
        )
        item["impact_score"] = max(item["impact_score"], float(row["impact_score"] or 0))
        published = row["published_on"]
        if published is not None and (item["published_on"] is None or published < item["published_on"]):
            item["published_on"] = published
    return facts


async def get_cve_facts(session: AsyncSession, cve_id: str) -> dict | None:
    """CVE-level facts for a revisited detail, or None if StackRox has no rows."""
    return (await get_cve_facts_bulk(session, [cve_id])).get(cve_id)


async def get_all_cves(
    session: AsyncSession,
    min_cvss: float = 0.0,
    min_epss: float = 0.0,
    always_show_cve_ids: set[str] | None = None,
    *,
    include_age_origin: bool = False,
) -> list[dict]:
    """All CVEs across all namespaces — for sec team."""
    always_show = list(always_show_cve_ids or [])
    # Without a positive threshold the prune cannot drop a row and only costs time.
    prune_clause = f"WHERE {EFFECTIVE_THRESHOLD_PRUNE}" if min_cvss > 0 or min_epss > 0 else ""

    sql = text(f"""
        WITH {CVE_ROWS_CTE}
        {_org_cve_aggregate("cve_rows", include_age_origin)}
        {prune_clause}
        GROUP BY ic.cvebaseinfo_cve
        HAVING (
            (
                MAX(COALESCE(ic.cvss, 0)) >= :min_cvss
                AND MAX(COALESCE(ic.cvebaseinfo_epss_epssprobability, 0)) >= :min_epss
            )
            OR ic.cvebaseinfo_cve = ANY(:always_show)
        )
        ORDER BY severity DESC, cvss DESC, ic.cvebaseinfo_cve COLLATE "C"
    """)
    result = await session.execute(
        sql, {"min_cvss": min_cvss, "min_epss": min_epss, "always_show": always_show, **await effective_score_params()}
    )
    return [_row_with_fixed_by(row) for row in result]


def _cve_age_column(include_age_origin: bool) -> str:
    if include_age_origin:
        return "MIN(ic.firstimageoccurrence) AT TIME ZONE current_setting('TimeZone') AS age_origin,"
    return ""


def _org_cve_aggregate(source: str, include_age_origin: bool) -> str:
    return f"""SELECT
            ic.cvebaseinfo_cve              AS cve_id,
            MAX(ic.severity)                AS severity,
            MAX(COALESCE(ic.cvss, 0))       AS cvss,
            MAX(COALESCE(ic.cvebaseinfo_epss_epssprobability, 0)) AS epss_probability,
            MAX(COALESCE(ic.impactscore, 0)) AS impact_score,
            NULLIF(MAX(COALESCE(comp.operatingsystem, '')), '') AS operating_system,
            MIN(ic.firstimageoccurrence)    AS first_seen,
            {_cve_age_column(include_age_origin)}
            MIN(ic.cvebaseinfo_publishedon) AS published_on,
            MIN(ic.fixavailabletimestamp)   AS fix_available_since,
            COUNT(DISTINCT ic.image_id)     AS affected_images,
            COUNT(DISTINCT ic.deployments_id) AS affected_deployments,
            BOOL_OR(COALESCE(ic.isfixable, false)) AS fixable,
            {FIXED_BY_CANDIDATES_SQL},
            {ORIGINS_SQL}
        FROM deployments d
        JOIN {source} ic ON ic.deployments_id = d.id
        LEFT JOIN image_component_v2 comp ON comp.id = ic.componentid"""


async def get_ui_cve_facts(session: AsyncSession) -> list[dict]:
    result = await session.execute(
        text(f"""
            WITH {RAW_CVE_ROWS_CTE}
            {_org_cve_aggregate("cve_rows_raw", True)}
            GROUP BY ic.cvebaseinfo_cve
            ORDER BY ic.cvebaseinfo_cve COLLATE "C"
        """)
    )
    return [_row_with_fixed_by(row) for row in result]


async def get_cve_protobuf_data(
    session: AsyncSession,
    cve_id: str,
    namespaces: list[tuple[str, str]],
) -> dict | None:
    """Fetch serialized protobuf + advisory columns for a single CVE.

    Not built on CVE_ROWS_CTE because it needs the bytea `serialized` column.
    The OR join is acceptable here: the query is a single-CVE LIMIT 1 lookup
    driven by the indexed cvebaseinfo_cve. The ORDER BY prefers a v2-model row,
    which carries the fresher scan data.
    """
    if not namespaces:
        return None

    ns_fragment, ns_params = _namespace_filter(namespaces)

    sql = text(f"""
        SELECT ic.serialized, ic.advisory_name, ic.advisory_link
        FROM deployments d
        JOIN deployments_containers dc ON dc.deployments_id = d.id
        JOIN image_cves_v2 ic ON (ic.imageidv2 = dc.image_idv2 OR ic.imageid = dc.image_id)
        WHERE {ns_fragment}
          AND ic.cvebaseinfo_cve = :cve_id
          AND ic.serialized IS NOT NULL
        ORDER BY (ic.imageidv2 IS NOT NULL) DESC
        LIMIT 1
    """)
    result = await session.execute(sql, {"cve_id": cve_id, **ns_params})
    row = result.fetchone()
    return dict(row._mapping) if row else None


async def get_cve_protobuf_data_all(
    session: AsyncSession,
    cve_id: str,
) -> dict | None:
    """Fetch serialized protobuf + advisory for a CVE (all namespaces, sec team)."""
    sql = text("""
        SELECT ic.serialized, ic.advisory_name, ic.advisory_link
        FROM image_cves_v2 ic
        WHERE ic.cvebaseinfo_cve = :cve_id
          AND ic.serialized IS NOT NULL
        ORDER BY (ic.imageidv2 IS NOT NULL) DESC
        LIMIT 1
    """)
    result = await session.execute(sql, {"cve_id": cve_id})
    row = result.fetchone()
    return dict(row._mapping) if row else None


async def get_first_system_occurrence(session: AsyncSession, cve_id: str) -> datetime | None:
    """Earliest org-wide occurrence of a CVE from image_cve_infos.

    Sec-team-only signal: it crosses namespace visibility boundaries, so the
    caller must enforce that gate. Kept out of the dashboard's get_all_cves
    aggregation because the LEFT JOIN fans out (multiple image_cve_infos rows
    per CVE) and the field is only consumed in CVE detail.
    """
    sql = text("""
        SELECT MIN(firstsystemoccurrence) AS first_system_occurrence
        FROM image_cve_infos
        WHERE cve = :cve_id
    """)
    result = await session.execute(sql, {"cve_id": cve_id})
    row = result.fetchone()
    return row.first_system_occurrence if row else None


async def cve_visible_in_namespaces(
    session: AsyncSession,
    cve_id: str,
    namespaces: list[tuple[str, str]],
) -> bool:
    """True if the CVE affects any deployment in the given namespaces.

    Mirrors the access rule of ``get_cve_detail`` (no thresholds) as a cheap
    existence probe for access checks.
    """
    if not namespaces:
        return False

    ns_fragment, ns_params = _namespace_filter(namespaces)

    sql = text(f"""
        WITH {CVE_ROWS_CTE}
        SELECT 1
        FROM deployments d
        JOIN cve_rows ic ON ic.deployments_id = d.id
        WHERE {ns_fragment}
          AND ic.cvebaseinfo_cve = :cve_id
        LIMIT 1
    """)

    result = await session.execute(sql, {"cve_id": cve_id, **ns_params, **await effective_score_params()})
    return result.first() is not None


async def cves_visible_in_namespaces(
    session: AsyncSession,
    cve_ids: list[str],
    namespaces: list[tuple[str, str]] | None,
) -> set[str]:
    """Subset of ``cve_ids`` that affect any deployment in the given namespaces.

    Batched form of ``cve_visible_in_namespaces``. ``namespaces=None`` means no
    namespace filter (all-namespace users); the CVE must still affect at least
    one deployment, mirroring ``get_cve`` which 404s otherwise.
    """
    if not cve_ids:
        return set()
    if namespaces is not None and not namespaces:
        return set()

    ns_where = ""
    ns_params: dict[str, str] = {}
    if namespaces is not None:
        ns_fragment, ns_params = _namespace_filter(namespaces)
        ns_where = f"AND {ns_fragment}"

    sql = text(f"""
        WITH {CVE_ROWS_CTE}
        SELECT DISTINCT ic.cvebaseinfo_cve AS cve_id
        FROM deployments d
        JOIN cve_rows ic ON ic.deployments_id = d.id
        WHERE ic.cvebaseinfo_cve = ANY(:cve_ids)
          {ns_where}
    """)

    result = await session.execute(sql, {"cve_ids": list(cve_ids), **ns_params, **await effective_score_params()})
    return {row.cve_id for row in result}
