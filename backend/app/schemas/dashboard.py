from pydantic import BaseModel

from .cve import CveListItem, SeverityLevel


class SeverityCount(BaseModel):
    severity: SeverityLevel
    count: int


class NamespaceCveCount(BaseModel):
    namespace: str
    count: int
    critical: int = 0
    important: int = 0
    moderate: int = 0
    low: int = 0
    unknown: int = 0
    cluster_count: int = 1


class CveTrendPoint(BaseModel):
    date: str  # ISO week start (Monday), YYYY-MM-DD
    critical: int = 0
    important: int = 0
    moderate: int = 0
    low: int = 0


class EpssMatrixPoint(BaseModel):
    cve_id: str
    aliases: list[str] = []
    cvss: float
    epss: float
    severity: SeverityLevel
    fixable: bool = False
    is_kev: bool | None = None
    known_ransomware_campaign: bool | None = None


class ClusterHeatmapRow(BaseModel):
    cluster: str
    unknown: int
    low: int
    moderate: int
    important: int
    critical: int
    total: int


class AgingBucket(BaseModel):
    bucket: str  # "0-7 Tage", "8-30 Tage", etc.
    count: int


class MttrSeverity(BaseModel):
    severity: SeverityLevel
    avg_days: float
    count: int


class RiskAcceptancePipeline(BaseModel):
    requested: int
    approved: int
    rejected: int
    expired: int


class FixabilityCount(BaseModel):
    fixable: int
    unfixable: int


class FixFirstExcluded(BaseModel):
    """Visible dashboard CVEs left out of ``fix_first_cves``, by reason."""

    risk_accepted: int
    below_threshold: int


class CveHistoryPoint(BaseModel):
    date: str  # YYYY-MM-DD
    critical: int = 0
    important: int = 0
    moderate: int = 0
    low: int = 0
    unknown: int = 0


class ThresholdPreview(BaseModel):
    total_cves: int
    visible_cves: int
    hidden_cves: int


class DashboardData(BaseModel):
    stat_total_cves: int
    stat_escalations: int
    stat_upcoming_escalations: int
    stat_fixable_critical_cves: int
    stat_open_risk_acceptances: int
    stat_fix_overdue_cves: int
    stat_in_remediation: int
    # Current visible CVEs flagged CISA KEV / known ransomware campaign; same set
    # as the /cves list with kev_only / ransomware_only in the same scope.
    stat_kev_cves: int
    stat_ransomware_cves: int
    fix_overdue_threshold_days: int
    severity_distribution: list[SeverityCount]
    cves_per_namespace: list[NamespaceCveCount]
    priority_cves: list[CveListItem]
    high_epss_cves: list[CveListItem]  # top 5 by EPSS
    cve_trend: list[CveTrendPoint]
    epss_matrix: list[EpssMatrixPoint]
    cluster_heatmap: list[ClusterHeatmapRow]
    aging_distribution: list[AgingBucket]
    risk_acceptance_pipeline: RiskAcceptancePipeline
    fixability_breakdown: FixabilityCount
    cve_history: list[CveHistoryPoint]
    mttr_by_severity: list[MttrSeverity]
    fix_first_cves: list[CveListItem]
    fix_first_excluded: FixFirstExcluded
