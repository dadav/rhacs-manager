"""Deployment-specific findings and data minimization for the Lightspeed payload (ADR 0014)."""

import json

import pytest

from app.i18n import ApiError
from app.schemas.cve import SeverityLevel
from app.services import impact_analysis_service as svc

DEPLOYMENT_ID = "11111111-1111-1111-1111-111111111111"


def _row(image_name: str, image_id: str, component: str, **overrides) -> dict:
    return {
        "deployment_id": DEPLOYMENT_ID,
        "deployment_name": "payments-api",
        "namespace": "payments",
        "cluster_name": "cluster-a",
        "image_id": image_id,
        "image_name": image_name,
        "component_name": component,
        "component_version": "1.0",
        "fixable": True,
        "fixed_by": "1.1",
        "severity": 3,
        "cvss": 7.5,
        "epss_probability": 0.2,
        **overrides,
    }


ROWS = [
    _row("registry.internal/payments/api:2.0", "sha256:bbb", "libfoo"),
    _row("registry.internal/payments/sidecar:1.0", "sha256:aaa", "libfoo", fixable=False, fixed_by=None),
    _row("registry.internal/payments/api:2.0", "sha256:bbb", "libbar", severity=4, cvss=9.1, epss_probability=0.5),
]


def test_multiple_images_get_stable_neutral_labels():
    context = svc.build_impact_context("CVE-2024-0001", ROWS, description="desc", is_kev=True)
    images = {image.label: image.image_name for image in context.preview.images}
    assert images == {
        "image-1": "registry.internal/payments/api:2.0",
        "image-2": "registry.internal/payments/sidecar:1.0",
    }
    assert [(f.image_label, f.component_name) for f in context.preview.findings] == [
        ("image-1", "libfoo"),
        ("image-2", "libfoo"),
        ("image-1", "libbar"),
    ]
    payload_images = {img["image"]: [c["name"] for c in img["components"]] for img in context.payload["images"]}
    assert payload_images == {"image-1": ["libfoo", "libbar"], "image-2": ["libfoo"]}


def test_payload_carries_cve_facts_but_no_location_or_registry_names():
    context = svc.build_impact_context("CVE-2024-0001", ROWS, description="desc", is_kev=None)
    payload = context.payload
    assert payload["severity"] == "critical"
    assert payload["cvss"] == 9.1
    assert payload["epss_probability"] == 0.5
    assert payload["cisa_kev"] is None
    assert payload["description"] == "desc"
    assert set(payload) == {"cve_id", "description", "severity", "cvss", "epss_probability", "cisa_kev", "images"}

    dumped = json.dumps(payload)
    for local in ("payments", "cluster-a", "registry.internal", "sha256:", DEPLOYMENT_ID, "sidecar"):
        assert local not in dumped
    # The preview shows exactly what is sent.
    assert context.preview.transmitted == payload
    assert context.preview.context_chars == len(json.dumps(payload, ensure_ascii=False))


def test_missing_scores_are_sent_as_unknown_not_zero():
    rows = [_row("img", "sha256:a", "libfoo", cvss=0, epss_probability=0, severity=0)]
    payload = svc.build_impact_context("CVE-2024-0002", rows, description=None, is_kev=False).payload
    assert payload["cvss"] is None
    assert payload["epss_probability"] is None
    assert payload["severity"] == "unknown"
    assert payload["cisa_kev"] is False


def test_preview_keeps_local_names_for_display():
    preview = svc.build_impact_context("CVE-2024-0001", ROWS, description=None, is_kev=None).preview
    assert (preview.deployment_name, preview.namespace, preview.cluster_name) == (
        "payments-api",
        "payments",
        "cluster-a",
    )
    assert preview.severity == SeverityLevel.CRITICAL


def test_findings_of_several_deployments_are_rejected():
    rows = [*ROWS, _row("img", "sha256:c", "libfoo", deployment_id="22222222-2222-2222-2222-222222222222")]
    with pytest.raises(ValueError, match="2 deployments"):
        svc.build_impact_context("CVE-2024-0001", rows, description=None, is_kev=None)


def test_empty_findings_are_rejected():
    with pytest.raises(ValueError):
        svc.build_impact_context("CVE-2024-0001", [], description=None, is_kev=None)


def test_oversized_context_is_reported_not_truncated():
    with pytest.raises(ApiError) as excinfo:
        svc.build_impact_context("CVE-2024-0001", ROWS, description="x" * svc.MAX_CONTEXT_CHARS, is_kev=None)
    assert excinfo.value.status_code == 422
