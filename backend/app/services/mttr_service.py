"""Mean time to remediate: shared by the dashboard MTTR chart and the business metrics.

Exposure = resolved_at - first_seen, where first_seen is the earliest StackRox
occurrence of the CVE in any image (scope-independent). Both timestamps are naive
UTC (StackRox stores timestamp-without-tz), so they compare directly.
"""

from collections import defaultdict
from datetime import datetime

from sqlalchemy import select, tuple_

from ..database import AppSessionLocal, StackRoxSessionLocal
from ..models.remediation import Remediation
from ..schemas.cve import SeverityLevel
from ..schemas.dashboard import MttrSeverity
from ..stackrox import queries as sx


def exposure_seconds(resolved_at: datetime, first_seen: datetime | None) -> float | None:
    """Seconds from first StackRox sighting to resolution; None when unknown or negative."""
    if first_seen is None:
        return None
    seconds = (resolved_at - first_seen).total_seconds()
    return seconds if seconds >= 0 else None


async def mttr_by_severity(ns_list: list[tuple[str, str]] | None) -> list[MttrSeverity]:
    """Average exposure in days of resolved remediations, grouped by CVE severity.

    ``ns_list`` holds (namespace, cluster) pairs; None or empty means org-wide.
    """
    async with AppSessionLocal() as app_db:
        query = select(Remediation.cve_id, Remediation.resolved_at).where(Remediation.resolved_at.isnot(None))
        if ns_list:
            query = query.where(tuple_(Remediation.namespace, Remediation.cluster_name).in_(ns_list))
        rows = (await app_db.execute(query)).all()

    if not rows:
        return []

    async with StackRoxSessionLocal() as sx_db:
        cve_info = await sx.get_cve_severity_and_first_seen(sx_db, list({r.cve_id for r in rows}))

    days_by_severity: dict[int, list[float]] = defaultdict(list)
    for row in rows:
        info = cve_info.get(row.cve_id)
        if not info:
            continue
        severity, first_seen = info
        seconds = exposure_seconds(row.resolved_at, first_seen)
        if seconds is None:
            continue
        days_by_severity[severity].append(seconds / 86400.0)

    return [
        MttrSeverity(
            severity=SeverityLevel(severity),
            avg_days=round(sum(days) / len(days), 4),
            count=len(days),
        )
        for severity, days in sorted(days_by_severity.items())
    ]
