"""Deployment-specific RHACS findings for the Lightspeed impact analysis (ADR 0014).

Builds the data object sent to Lightspeed from the StackRox rows of exactly one
visible deployment. Data minimization: the payload carries CVE facts, neutral
image labels and component data only, never deployment, cluster, namespace,
registry or image names, manifests, environment variables, contacts or comments.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from ..i18n import ApiError
from ..schemas.cve import SeverityLevel
from ..schemas.impact_analysis import ImpactAnalysisFinding, ImpactAnalysisImage, ImpactAnalysisPreview

# Upper bound for the serialized data object embedded in the prompt. Larger
# contexts are rejected with an explicit error instead of being cut.
MAX_CONTEXT_CHARS = 24_000

SEVERITY_NAMES = {
    SeverityLevel.UNKNOWN: "unknown",
    SeverityLevel.LOW: "low",
    SeverityLevel.MODERATE: "moderate",
    SeverityLevel.IMPORTANT: "important",
    SeverityLevel.CRITICAL: "critical",
}


@dataclass(frozen=True)
class ImpactContext:
    preview: ImpactAnalysisPreview
    payload: dict[str, Any]


def _severity(rows: Sequence[dict]) -> SeverityLevel:
    value = max(int(r.get("severity") or 0) for r in rows)
    try:
        return SeverityLevel(value)
    except ValueError:
        return SeverityLevel.UNKNOWN


def _score_or_none(value: float) -> float | None:
    # StackRox reports missing scores as 0 after COALESCE; 0 is never a real CVSS/EPSS value.
    return value if value > 0 else None


def build_impact_context(
    cve_id: str,
    rows: Sequence[dict],
    *,
    description: str | None,
    is_kev: bool | None,
) -> ImpactContext:
    """Turn the findings of one deployment into the preview and the Lightspeed payload.

    ``rows`` come from ``get_deployment_cve_findings`` and must be non-empty and
    belong to a single deployment. Images get labels ``image-1..n`` in a stable
    order (image name, then image id) so the preview and the analysis match.
    """
    if not rows:
        raise ValueError("build_impact_context needs at least one finding row")
    deployment_ids = {str(r["deployment_id"]) for r in rows}
    if len(deployment_ids) != 1:
        raise ValueError(f"findings span {len(deployment_ids)} deployments, expected exactly one")

    image_keys = sorted({(r.get("image_name") or "", str(r.get("image_id") or "")) for r in rows})
    labels = {key: f"image-{index}" for index, key in enumerate(image_keys, start=1)}
    images = [ImpactAnalysisImage(label=labels[key], image_name=key[0], image_id=key[1]) for key in image_keys]

    findings: list[ImpactAnalysisFinding] = []
    components_by_label: dict[str, list[dict[str, Any]]] = {label: [] for label in labels.values()}
    for row in rows:
        label = labels[(row.get("image_name") or "", str(row.get("image_id") or ""))]
        finding = ImpactAnalysisFinding(
            image_label=label,
            component_name=row.get("component_name"),
            component_version=row.get("component_version"),
            fixable=bool(row.get("fixable")),
            fixed_by=row.get("fixed_by"),
        )
        findings.append(finding)
        components_by_label[label].append(
            {
                "name": finding.component_name,
                "version": finding.component_version,
                "fixable": finding.fixable,
                "fixed_by": finding.fixed_by,
            }
        )

    severity = _severity(rows)
    cvss = round(max(float(r.get("cvss") or 0) for r in rows), 1)
    epss = round(max(float(r.get("epss_probability") or 0) for r in rows), 5)
    payload: dict[str, Any] = {
        "cve_id": cve_id,
        "description": description,
        "severity": SEVERITY_NAMES[severity],
        "cvss": _score_or_none(cvss),
        "epss_probability": _score_or_none(epss),
        "cisa_kev": is_kev,
        "images": [{"image": label, "components": components} for label, components in components_by_label.items()],
    }
    context_chars = len(json.dumps(payload, ensure_ascii=False))
    if context_chars > MAX_CONTEXT_CHARS:
        raise ApiError(422, "lightspeed_context_too_large", size=context_chars, limit=MAX_CONTEXT_CHARS)

    first = rows[0]
    preview = ImpactAnalysisPreview(
        cve_id=cve_id,
        deployment_id=str(first["deployment_id"]),
        deployment_name=first["deployment_name"],
        namespace=first["namespace"],
        cluster_name=first["cluster_name"],
        severity=severity,
        cvss=cvss,
        epss_probability=epss,
        is_kev=is_kev,
        images=images,
        findings=findings,
        transmitted=payload,
        context_chars=context_chars,
        max_context_chars=MAX_CONTEXT_CHARS,
    )
    return ImpactContext(preview=preview, payload=payload)
