"""CVE impact analysis with a chat model (ADR 0016).

``transmitted`` is the exact data object sent as the user message. The
local ``image_name``/deployment/cluster/namespace fields are shown to the caller
only and are never sent.
"""

from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from .cve import SeverityLevel


class ImpactAnalysisRequest(BaseModel):
    deployment_id: UUID


class ImpactAnalysisImage(BaseModel):
    label: str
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
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    summary: str = Field(min_length=1, max_length=4000)
    impacts: list[str] = Field(max_length=20)
    prerequisites: list[str] = Field(max_length=20)
    recommendations: list[str] = Field(max_length=20)
    open_questions: list[str] = Field(max_length=20)


class ImpactAnalysisResult(ImpactAnalysisPreview):
    analysis: ImpactAnalysisSections
    duration_ms: int
