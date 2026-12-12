from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class ResponsibilityWorkload(BaseModel):
    """One StackRox deployment from the current inventory with all its image repositories."""

    cluster_name: str
    namespace: str
    deployment_id: str
    deployment_name: str
    repositories: list[str]


class ResponsibilityRuleCreate(BaseModel):
    cluster_name: str = Field(min_length=1, max_length=255)
    namespace: str = Field(min_length=1, max_length=255)
    deployment_id: str = Field(min_length=1, max_length=64)
    repositories: list[str] = Field(min_length=1, max_length=100)


class ResponsibilityRuleUpdate(BaseModel):
    version: int = Field(ge=1)
    repositories: list[str] = Field(min_length=1, max_length=100)


class ResponsibilityRuleResponse(ResponsibilityWorkload):
    id: str
    # Key stored on platform remediations of this rule: "rule:<id>".
    responsibility_key: str
    version: int
    # Confirmed repositories no longer present in the current inventory (all of them
    # when the deployment itself is gone).
    missing_repositories: list[str]
    deployment_missing: bool = False
    created_by_name: str | None = None
    created_at: datetime
    updated_at: datetime


class RepositorySuggestion(BaseModel):
    repository: str
    deployment_count: int


class RepositoryPreviewItem(ResponsibilityWorkload):
    """One current deployment running the previewed repository.

    ``status``: ``new`` (no rule yet), ``extend`` (rule without this repository) or
    ``assigned`` (rule already contains it). ``rule_id``/``rule_version`` describe the
    rule state the preview saw and must be sent back unchanged on bulk assignment.
    """

    status: Literal["new", "extend", "assigned"]
    rule_id: str | None = None
    rule_version: int | None = None


class RepositoryPreview(BaseModel):
    repository: str
    items: list[RepositoryPreviewItem]


class BulkAssignTarget(BaseModel):
    cluster_name: str = Field(min_length=1, max_length=255)
    namespace: str = Field(min_length=1, max_length=255)
    deployment_id: str = Field(min_length=1, max_length=64)
    rule_id: str | None = Field(default=None, max_length=64)
    rule_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _rule_state_complete(self) -> "BulkAssignTarget":
        if (self.rule_id is None) != (self.rule_version is None):
            raise ValueError("rule_id and rule_version must be given together")
        return self


class BulkAssignRequest(BaseModel):
    repository: str = Field(min_length=1, max_length=512)
    targets: list[BulkAssignTarget] = Field(min_length=1, max_length=2000)


class BulkAssignResult(BaseModel):
    created: int
    extended: int
    unchanged: int
