from datetime import datetime

from pydantic import BaseModel, Field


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
