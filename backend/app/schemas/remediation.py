from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

RemediationStatusType = Literal["open", "in_progress", "resolved", "verified", "wont_fix"]
# "namespace" (owning team) or "rule:<responsibility rule id>" (platform team, ADR 0013).
ResponsibilityKey = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^(namespace|rule:[0-9a-fA-F-]{36})$")]
ResponsibilityLabel = Literal["namespace", "platform"]


class RemediationCreate(BaseModel):
    cve_id: str = Field(pattern=r"^CVE-\d{4}-\d+$")
    namespace: str = Field(min_length=1, max_length=255)
    cluster_name: str = Field(min_length=1, max_length=255)
    responsibility_key: ResponsibilityKey = "namespace"
    assigned_to: str | None = None
    target_date: date | None = None
    notes: str | None = Field(default=None, max_length=5000)


class RemediationTarget(BaseModel):
    namespace: str = Field(min_length=1, max_length=255)
    cluster_name: str = Field(min_length=1, max_length=255)
    responsibility_key: ResponsibilityKey = "namespace"


class RemediationBatchCreate(BaseModel):
    """Create one remediation per target pair of a single CVE (all-or-nothing)."""

    cve_id: str = Field(pattern=r"^CVE-\d{4}-\d+$")
    # Keep max_length in sync with MAX_REMEDIATION_TARGETS in frontend/src/api/remediations.ts.
    targets: list[RemediationTarget] = Field(min_length=1, max_length=200)
    assigned_to: str | None = None
    target_date: date | None = None
    notes: str | None = Field(default=None, max_length=5000)


class RemediationUpdate(BaseModel):
    status: RemediationStatusType | None = None
    assigned_to: str | None = None
    target_date: date | None = None
    notes: str | None = Field(default=None, max_length=5000)
    wont_fix_reason: str | None = Field(default=None, max_length=2000)


class RemediationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    cve_id: str
    aliases: list[str] = []
    namespace: str
    cluster_name: str
    responsibility_key: str = "namespace"
    responsibility: ResponsibilityLabel = "namespace"
    # Deployment name of the platform rule; None for namespace work or a deleted rule.
    responsibility_deployment_name: str | None = None
    status: str
    assigned_to: str | None
    assigned_to_name: str | None = None
    created_by: str
    created_by_name: str
    resolved_by: str | None
    resolved_by_name: str | None = None
    target_date: date | None
    notes: str | None
    wont_fix_reason: str | None = None
    resolved_at: datetime | None
    verified_at: datetime | None
    created_at: datetime
    updated_at: datetime
    is_overdue: bool = False
    # Resolved by the scheduler because StackRox no longer reports the CVE there.
    auto_resolved: bool = False


class RemediationStats(BaseModel):
    open: int = 0
    in_progress: int = 0
    resolved: int = 0
    verified: int = 0
    wont_fix: int = 0
    overdue: int = 0
