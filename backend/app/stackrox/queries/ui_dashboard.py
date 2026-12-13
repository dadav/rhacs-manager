from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ._common import _namespace_filter, scan_findings_cte, scan_images_cte

RAW_SCORES = """
    MAX(ic.severity) AS severity,
    MAX(COALESCE(ic.cvss::float8, 0)) AS cvss,
    MAX(COALESCE(ic.epss::float8, 0)) AS epss
"""
SCORE_COLUMNS = "ic.cvebaseinfo_cve AS cve_id, ic.severity, ic.cvss, ic.cvebaseinfo_epss_epssprobability AS epss"


async def get_dashboard_locations(session: AsyncSession, namespaces: list[tuple[str, str]] | None = None) -> list[dict]:
    if namespaces == []:
        return []
    scope, params = _namespace_filter(namespaces) if namespaces else ("", {})
    sql = text(f"""
        WITH {scan_images_cte(f"WHERE {scope}" if scope else "")},
        {scan_findings_cte(SCORE_COLUMNS)},
        scan_cves AS (
            SELECT is_v2, scan_id, cve_id, {RAW_SCORES}
            FROM scan_findings ic
            GROUP BY is_v2, scan_id, cve_id
        ),
        locations AS (
            SELECT DISTINCT is_v2, scan_id, namespace, clustername FROM scan_locations
        ), local_scores AS (
            SELECT l.namespace, l.clustername AS cluster, ic.cve_id, {RAW_SCORES}
            FROM scan_cves ic
            JOIN locations l USING (is_v2, scan_id)
            GROUP BY l.namespace, l.clustername, ic.cve_id
        )
        SELECT cve_id, severity, cvss, epss, ARRAY_AGG(namespace) AS namespaces, ARRAY_AGG(cluster) AS clusters
        FROM local_scores
        GROUP BY cve_id, severity, cvss, epss
    """)
    names: dict[str, str] = {}
    rows = []
    for row in await session.execute(sql, params):
        fact = dict(row._mapping)
        for field in ("namespaces", "clusters"):
            fact[field] = tuple(names.setdefault(name, name) for name in fact[field])
        rows.append(fact)
    return rows


async def get_dashboard_trend_occurrences(session: AsyncSession, since: datetime, stable_since: datetime) -> list[dict]:
    """Only timestamps near the rolling cutoff can expire during this snapshot's lifetime."""
    findings = scan_findings_cte(
        f"{SCORE_COLUMNS}, ic.firstimageoccurrence", where="WHERE ic.firstimageoccurrence >= :since"
    )
    sql = text(f"""
        WITH {scan_images_cte()},
        {findings}
        SELECT cve_id, MIN(firstimageoccurrence) AS first_seen, {RAW_SCORES}
        FROM scan_findings ic
        GROUP BY cve_id, CASE WHEN firstimageoccurrence < :stable_since THEN firstimageoccurrence END
    """)
    return [dict(row._mapping) for row in await session.execute(sql, {"since": since, "stable_since": stable_since})]
