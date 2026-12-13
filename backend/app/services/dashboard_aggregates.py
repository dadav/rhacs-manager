from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta

from ..stackrox.effective_scores import Score
from ..stackrox.queries.fixability import bucket_cve_ages

SEVERITY_NAMES = {0: "unknown", 1: "low", 2: "moderate", 3: "important", 4: "critical"}


def summarize_cves(cves: list[dict], *, empty_scope: bool) -> tuple[list[dict], list[dict], list[dict], dict]:
    severity = Counter(row["severity"] for row in cves)
    distribution = [
        {"severity": value, "count": severity[value]}
        for value in sorted(severity, key=lambda value: (value is None, value))
    ]
    matrix = [
        {
            "cve_id": row["cve_id"],
            "cvss": row["cvss"],
            "epss": row["epss_probability"],
            "severity": row["severity"],
            "fixable": row["fixable"],
        }
        for row in cves
    ]
    now = datetime.now(UTC)
    ages = [(now - row["age_origin"]).total_seconds() / 86400 for row in cves if row.get("age_origin") is not None]
    fixable = sum(bool(row["fixable"]) for row in cves)
    return (
        distribution,
        matrix,
        [] if empty_scope else bucket_cve_ages(ages),
        {
            "fixable": fixable,
            "unfixable": len(cves) - fixable,
        },
    )


def _score(row: Mapping, scores: Mapping[str, Score]) -> tuple[int | None, float, float]:
    score = scores.get(row["cve_id"])
    return (score.severity, score.cvss, score.epss) if score else (row["severity"], row["cvss"], row["epss"])


def _merge_score(
    left: tuple[int | None, float, float], right: tuple[int | None, float, float]
) -> tuple[int | None, float, float]:
    left_severity, left_cvss, left_epss = left
    right_severity, right_cvss, right_epss = right
    severity = (
        max(left_severity, right_severity)
        if left_severity is not None and right_severity is not None
        else (left_severity if left_severity is not None else right_severity)
    )
    return severity, max(left_cvss, right_cvss), max(left_epss, right_epss)


def summarize_locations(
    rows: Sequence[Mapping],
    scores: Mapping[str, Score],
    min_cvss: float,
    min_epss: float,
    always_show: set[str],
    exclude: set[str],
) -> tuple[list[dict], list[dict]]:
    ns_cves: dict[str, dict[str, int | None]] = defaultdict(dict)
    ns_clusters: dict[str, set[str]] = defaultdict(set)
    cve_clusters: dict[str, set[str]] = defaultdict(set)
    cve_scores: dict[str, tuple[int | None, float, float]] = {}
    for row in rows:
        cve = row["cve_id"]
        if cve is None or cve in exclude:
            continue
        score = _score(row, scores)
        severity, cvss, epss = score
        cve_scores[cve] = _merge_score(cve_scores[cve], score) if cve in cve_scores else score
        cve_clusters[cve].update(row["clusters"])
        if cve not in always_show and (cvss < min_cvss or epss < min_epss):
            continue
        for namespace, cluster in zip(row["namespaces"], row["clusters"], strict=True):
            if namespace is None:
                continue
            previous = ns_cves[namespace].get(cve)
            if previous is None or (severity is not None and severity > previous):
                ns_cves[namespace][cve] = severity
            if cluster is not None:
                ns_clusters[namespace].add(cluster)

    namespaces = []
    for namespace, cves in ns_cves.items():
        counts = Counter(cves.values())
        namespaces.append(
            {
                "namespace": namespace,
                "count": len(cves),
                "cluster_count": len(ns_clusters[namespace]),
                **{name: counts[severity] for severity, name in SEVERITY_NAMES.items()},
            }
        )
        namespaces[-1]["unknown"] += counts[None]
    namespaces.sort(key=lambda row: (-row["count"], row["namespace"]))

    by_cluster: dict[str, Counter] = defaultdict(Counter)
    for cve, (severity, cvss, epss) in cve_scores.items():
        if cve in always_show or (cvss >= min_cvss and epss >= min_epss):
            for cluster in cve_clusters[cve]:
                by_cluster[cluster][severity] += 1
    heatmap = []
    for cluster in sorted(by_cluster, key=lambda value: (value is None, value)):
        counts = by_cluster[cluster]
        row = dict.fromkeys(SEVERITY_NAMES.values(), 0)
        # Match the SQL pivot, including its treatment of NULL and unknown severity.
        for severity in sorted(counts, key=lambda value: (value is None, value)):
            row[SEVERITY_NAMES.get(severity, "unknown")] = counts[severity]
        heatmap.append({"cluster": cluster, "total": counts.total(), **row})
    return namespaces, heatmap


def summarize_trend(
    rows: Sequence[Mapping],
    scores: Mapping[str, Score],
    since: datetime,
    min_cvss: float,
    min_epss: float,
    always_show: set[str],
    exclude: set[str],
) -> list[dict]:
    cves: dict[str, tuple[datetime, tuple[int | None, float, float]]] = {}
    for row in rows:
        cve, seen = row["cve_id"], row["first_seen"]
        if cve is None or cve in exclude or seen < since:
            continue
        score = _score(row, scores)
        if cve in cves:
            first_seen, previous = cves[cve]
            cves[cve] = min(first_seen, seen), _merge_score(previous, score)
        else:
            cves[cve] = seen, score
    dates: dict[str, Counter] = defaultdict(Counter)
    for cve, (seen, (severity, cvss, epss)) in cves.items():
        if cve in always_show or (cvss >= min_cvss and epss >= min_epss):
            dates[seen.date().isoformat()][severity] += 1
    return [
        {"date": day, **{SEVERITY_NAMES[severity]: counts[severity] for severity in (4, 3, 2, 1)}}
        for day, counts in sorted(dates.items())
    ]


def trend_cutoff(days: int) -> datetime:
    return datetime.now(UTC).replace(tzinfo=None) - timedelta(days=days)
