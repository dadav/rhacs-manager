import enum
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from .comment import CommentInput, ContentSegment
from .risk_acceptance import RiskScope


class SeverityLevel(int, enum.Enum):
    UNKNOWN = 0
    LOW = 1
    MODERATE = 2
    IMPORTANT = 3
    CRITICAL = 4


class VulnOrigin(str, enum.Enum):
    """Vulnerability feed that produced a finding (StackRox ``storage.VulnOrigin``, ACS 4.11.6+).

    Names come from ``app.stackrox.vuln_origin.VULN_ORIGIN_NAMES``.
    """

    OTHER = "other"
    OSV = "osv"
    ALPINE = "alpine"
    AMAZON = "amazon"
    DEBIAN = "debian"
    ORACLE = "oracle"
    PHOTON = "photon"
    RED_HAT = "red_hat"
    SUSE = "suse"
    UBUNTU = "ubuntu"


class AffectedDeployment(BaseModel):
    deployment_id: str
    deployment_name: str
    namespace: str
    cluster_name: str
    image_name: str
    image_id: str = ""
    first_seen: datetime | None = None
    # Per-deployment coverage flags: a CVE-level risk acceptance / remediation /
    # false-positive may only apply to a subset of affected deployments.
    risk_acceptance_status: str | None = None
    remediation_status: str | None = None
    # Who owns this deployment image (ADR 0013): the namespace team or a confirmed
    # platform rule. "unknown" (rules unreadable) has no key and is not selectable.
    responsibility: Literal["namespace", "platform", "unknown"] = "namespace"
    responsibility_key: str | None = "namespace"
    responsibility_deployment_name: str | None = None
    is_suppressed: bool = False


class AffectedComponent(BaseModel):
    component_name: str
    component_version: str
    fixable: bool
    fixed_by: str | None
    # None for rows scanned before ACS 4.11.6.
    origin: VulnOrigin | None = None


class ComponentPlacement(BaseModel):
    image_name: str
    image_id: str
    component_name: str
    component_version: str
    source: str
    location: str | None
    embedded_in: str | None
    fixable: bool
    fixed_by: str | None
    cves_at_location: int | None


class CveOriginRating(BaseModel):
    """Severity/CVSS one feed assigns to a CVE. CVE-level values are the MAX across feeds."""

    origin: VulnOrigin | None
    severity: SeverityLevel
    cvss: float
    components: int


class CveListItem(BaseModel):
    cve_id: str
    aliases: list[str] = []
    severity: SeverityLevel
    cvss: float
    epss_probability: float
    impact_score: float
    fixable: bool
    fixed_by: str | None
    affected_images: int
    affected_deployments: int
    first_seen: datetime | None
    published_on: datetime | None = None
    fix_available_since: datetime | None = None
    operating_system: str | None = None
    origins: list[VulnOrigin] = []
    has_priority: bool = False
    priority_level: str | None = None
    priority_deadline: datetime | None = None
    component_names: list[str] = []
    has_risk_acceptance: bool = False
    risk_acceptance_status: str | None = None
    risk_acceptance_id: str | None = None
    is_suppressed: bool = False
    suppression_requested: bool = False
    remediation_status: str | None = None
    # Who is affected in the visible scope (ADR 0013); only set by /cves and exports.
    responsibility: Literal["namespace", "platform", "mixed", "unknown"] = "namespace"
    no_longer_affected: bool = False
    # The requesting user follows this CVE (services/cve_subscription_service.py).
    is_subscribed: bool = False
    # RHACS 5.0 threat signals (app/stackrox/threat_signals.py). None = unknown,
    # which is not the same as "not flagged". Only opted-in views fill these.
    is_kev: bool | None = None
    known_ransomware_campaign: bool | None = None


class CveReference(BaseModel):
    uri: str
    tags: list[str] = []


class CvssMetricUrl(BaseModel):
    source: str
    url: str


class EscalationLocation(BaseModel):
    cluster_name: str
    namespace: str
    level: int
    triggered_at: datetime | None
    next_level: int | None
    next_level_at: datetime | None
    stopped_reason: Literal["risk_accepted", "suppressed"] | None


class ContactLocation(BaseModel):
    cluster_name: str
    namespace: str


class CveRiskAcceptanceSummary(BaseModel):
    """Active (requested or approved) risk acceptance the caller may see, as listed on CVE detail."""

    id: str
    status: str
    created_by: str
    created_by_name: str
    scope: RiskScope


class CveDetail(CveListItem):
    # True when the LLM impact analysis is configured (ADR 0016).
    impact_analysis_enabled: bool = False
    first_system_occurrence: datetime | None = None
    affected_deployments_list: list[AffectedDeployment] = []
    components: list[AffectedComponent] = []
    component_placements: list[ComponentPlacement] = []
    escalation_locations: list[EscalationLocation] = []
    origin_ratings: list[CveOriginRating] = []
    contact_emails: list[str] = Field(default_factory=list)
    # Email -> affected (cluster, namespace) pairs it covers, within the request scope.
    contact_email_locations: dict[str, list[ContactLocation]] = Field(default_factory=dict)
    summary: str | None = None
    link: str | None = None
    references: list[CveReference] = []
    cvss_metric_urls: list[CvssMetricUrl] = []
    advisory_name: str | None = None
    advisory_link: str | None = None
    priority_reason: str | None = None
    priority_set_by_name: str | None = None
    priority_created_at: datetime | None = None
    risk_acceptance_requested_at: datetime | None = None
    risk_acceptance_reviewed_at: datetime | None = None
    # All visible active acceptances, approved first then newest. The legacy
    # risk_acceptance_* fields keep describing only the first entry.
    active_risk_acceptances: list[CveRiskAcceptanceSummary] = Field(default_factory=list)
    escalation_level1_at: datetime | None = None
    escalation_level2_at: datetime | None = None
    escalation_level3_at: datetime | None = None
    escalation_level1_expected: datetime | None = None
    escalation_level2_expected: datetime | None = None
    escalation_level3_expected: datetime | None = None


class ImageCveGroup(BaseModel):
    image_name: str
    image_id: str
    total_cves: int
    critical_cves: int
    high_cves: int
    medium_cves: int
    low_cves: int
    max_cvss: float
    max_epss: float
    fixable_cves: int
    affected_deployments: int
    namespaces: list[str]
    clusters: list[str]


class ImageCveDetail(BaseModel):
    """CVEs for a specific image — lighter than full CveListItem."""

    cve_id: str
    aliases: list[str] = []
    severity: SeverityLevel
    cvss: float
    epss_probability: float
    impact_score: float
    fixable: bool
    fixed_by: str | None
    affected_deployments: int
    first_seen: datetime | None
    published_on: datetime | None = None
    fix_available_since: datetime | None = None
    # None = unknown (see CveListItem).
    is_kev: bool | None = None
    known_ransomware_campaign: bool | None = None


class ImageLayer(BaseModel):
    idx: int
    instruction: str
    value: str


class ImageCveTimelinePoint(BaseModel):
    month: str
    critical: int
    important: int
    moderate: int
    low: int


class ImageDetailResponse(BaseModel):
    image_id: str
    name_fullname: str
    name_registry: str | None = None
    name_remote: str | None = None
    name_tag: str | None = None
    os: str | None = None
    created: datetime | None = None
    last_scanned: datetime | None = None
    last_updated: datetime | None = None
    docker_user: str | None = None
    risk_score: float = 0.0
    top_cvss: float = 0.0
    component_count: int = 0
    cve_count: int = 0
    fixable_cves: int = 0
    critical_cves: int = 0
    high_cves: int = 0
    medium_cves: int = 0
    low_cves: int = 0
    layers: list[ImageLayer] = []
    cve_timeline: list[ImageCveTimelinePoint] = []
    cves: list[ImageCveDetail] = []


class CveListParams(BaseModel):
    page: int = 1
    page_size: int = 50
    search: str | None = None
    severity: SeverityLevel | None = None
    fixable: bool | None = None
    prioritized_only: bool = False
    sort_by: str = "severity"
    sort_desc: bool = True


class CveCommentCreate(CommentInput):
    pass


class CveCommentUpdate(CommentInput):
    pass


class EscalationContext(BaseModel):
    """Cluster/namespace/level of the escalation a comment is scoped to.

    Only returned to sec-team users; regular users always see null context.
    """

    cluster_name: str
    namespace: str
    level: int


class CveCommentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    cve_id: str
    user_id: str
    username: str
    # Current display name of the comment author (full_name or username fallback).
    display_name: str
    message: str
    # Enriched, ordered content segments; mention segments carry the current
    # display_name. Null for legacy rows that were never backfilled.
    content: list[ContentSegment] | None = None
    created_at: datetime
    updated_at: datetime | None = None
    is_sec_team: bool = False
    escalation_context: EscalationContext | None = None
