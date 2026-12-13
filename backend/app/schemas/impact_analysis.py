"""CVE impact analysis with OpenShift Lightspeed (ADR 0014).

``transmitted`` is the exact data object embedded in the Lightspeed prompt. The
local ``image_name``/deployment/cluster/namespace fields are shown to the caller
only and are never sent.
"""

from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from .cve import SeverityLevel


class ImpactAnalysisRequest(BaseModel):
    deployment_id: UUID


class ImpactAnalysisImage(BaseModel):
    label: str  # neutral label sent to Lightspeed, e.g. "image-1"
    image_id: str
    image_name: str  # local only


class ImpactAnalysisFinding(BaseModel):
    image_label: str
    component_name: str | None = None
    component_version: str | None = None
    fixable: bool = False
    fixed_by: str | None = None


class ImpactAnalysisPreview(BaseModel):
    cve_id: str
    deployment_id: str
    deployment_name: str
    namespace: str
    cluster_name: str
    severity: SeverityLevel
    cvss: float
    epss_probability: float
    is_kev: bool | None = None
    images: list[ImpactAnalysisImage]
    findings: list[ImpactAnalysisFinding]
    transmitted: dict[str, Any]
    context_chars: int
    max_context_chars: int


class ImpactAnalysisSections(BaseModel):
    summary: str = Field(min_length=1, max_length=4000)
    impacts: list[str] = Field(default_factory=list, max_length=20)
    prerequisites: list[str] = Field(default_factory=list, max_length=20)
    recommendations: list[str] = Field(default_factory=list, max_length=20)
    open_questions: list[str] = Field(default_factory=list, max_length=20)


class ImpactAnalysisResult(ImpactAnalysisPreview):
    analysis: ImpactAnalysisSections
    duration_ms: int
