from collections import defaultdict
from collections.abc import Mapping

from ..stackrox import ui_snapshots
from ..stackrox.effective_scores import effective_cve_scores


async def get_cached_image_groups(
    allowed: set[str], min_cvss: float, min_epss: float, always_show: set[str]
) -> list[dict] | None:
    if ui_snapshots.get_snapshot(ui_snapshots.IMAGES) is None:
        return None
    scores = await effective_cve_scores()
    snapshot = ui_snapshots.get_snapshot(ui_snapshots.IMAGES)
    if snapshot is None:
        return None
    if not allowed:
        return []

    scans: dict[tuple[bool, str], list[Mapping]] = defaultdict(list)
    for row in snapshot.rows:
        if row["cve_id"] in allowed:
            scans[row["is_v2"], row["scan_id"]].append(row)

    groups: dict[tuple[str | None, str], dict[tuple[bool, str], list[Mapping]]] = defaultdict(dict)
    for location in snapshot.image_locations:
        scan = location["is_v2"], location["scan_id"]
        if scan in scans:
            groups[location["image_name_fullname"], location["image_id"]][scan] = scans[scan]

    def values(row: Mapping) -> tuple[float, float]:
        score = scores.get(row["cve_id"])
        return (score.cvss, score.epss) if score else (row["cvss"], row["epss"])

    # A CVE can meet the conjunctive threshold using different scans of a digest.
    floors: dict[tuple[str, str], tuple[float, float]] = {}
    seen_scans = set()
    for (_, digest), group_scans in groups.items():
        for scan, findings in group_scans.items():
            if (digest, scan) in seen_scans:
                continue
            seen_scans.add((digest, scan))
            for row in findings:
                key = digest, row["cve_id"]
                cvss, epss = values(row)
                previous_cvss, previous_epss = floors.get(key, (float("-inf"), float("-inf")))
                floors[key] = max(previous_cvss, cvss), max(previous_epss, epss)
    visible = {
        key for key, (cvss, epss) in floors.items() if key[1] in always_show or (cvss >= min_cvss and epss >= min_epss)
    }

    result = {}
    contributing_scans = set()
    for (name, digest), group_scans in groups.items():
        severities = {key: set() for key in ("critical", "high", "medium", "low")}
        cves, fixable = set(), set()
        max_cvss = max_epss = float("-inf")
        for scan, findings in group_scans.items():
            for row in findings:
                cve_id = row["cve_id"]
                if (digest, cve_id) not in visible:
                    continue
                contributing_scans.add((name, digest, scan))
                cves.add(cve_id)
                cvss, epss = values(row)
                max_cvss, max_epss = max(max_cvss, cvss), max(max_epss, epss)
                if row["fixable"]:
                    fixable.add(cve_id)
                score = scores.get(cve_id)
                if score is not None:
                    label = {4: "critical", 3: "high", 2: "medium"}.get(score.severity)
                    if score.severity <= 1:
                        label = "low"
                    if label:
                        severities[label].add(cve_id)
                else:
                    for label, ids in severities.items():
                        if row[label]:
                            ids.add(cve_id)
        if cves:
            result[name, digest] = {
                "image_name": name,
                "image_id": digest,
                "total_cves": len(cves),
                "max_cvss": max_cvss,
                "max_epss": max_epss,
                "fixable_cves": len(fixable),
                **{f"{label}_cves": len(ids) for label, ids in severities.items()},
            }

    locations = defaultdict(lambda: (set(), set(), set()))
    for row in snapshot.image_locations:
        name, digest = row["image_name_fullname"], row["image_id"]
        if (name, digest, (row["is_v2"], row["scan_id"])) in contributing_scans:
            deployments, namespaces, clusters = locations[name, digest]
            deployments.add(row["deployment_id"])
            if row["namespace"] is not None:
                namespaces.add(row["namespace"])
            if row["clustername"] is not None:
                clusters.add(row["clustername"])
    for key, group in result.items():
        deployments, namespaces, clusters = locations[key]
        group.update(
            affected_deployments=len(deployments),
            namespaces=sorted(namespaces),
            clusters=sorted(clusters),
        )
    return sorted(
        result.values(),
        key=lambda row: (-row["total_cves"], row["image_name"] is None, row["image_name"], row["image_id"]),
    )
