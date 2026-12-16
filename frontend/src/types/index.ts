export enum Severity {
  UNKNOWN = 0,
  LOW = 1,
  MODERATE = 2,
  IMPORTANT = 3,
  CRITICAL = 4,
}

export enum RiskStatus {
  requested = 'requested',
  approved = 'approved',
  rejected = 'rejected',
  expired = 'expired',
}

export enum PriorityLevel {
  critical = 'critical',
  high = 'high',
  medium = 'medium',
  low = 'low',
}

export enum NotificationType {
  risk_comment = 'risk_comment',
  risk_approved = 'risk_approved',
  risk_rejected = 'risk_rejected',
  risk_expiring = 'risk_expiring',
  new_priority = 'new_priority',
  escalation = 'escalation',
  new_critical_cve = 'new_critical_cve',
  remediation_created = 'remediation_created',
  remediation_status = 'remediation_status',
  remediation_overdue = 'remediation_overdue',
  cve_subscription = 'cve_subscription',
}

export enum UserRole {
  team_member = 'team_member',
  sec_team = 'sec_team',
}

// Vulnerability feed that produced a finding (StackRox VulnOrigin, ACS 4.11.6+).
export type VulnOrigin =
  | 'other'
  | 'osv'
  | 'alpine'
  | 'amazon'
  | 'debian'
  | 'oracle'
  | 'photon'
  | 'red_hat'
  | 'suse'
  | 'ubuntu'

export const VULN_ORIGINS: VulnOrigin[] = [
  'red_hat', 'osv', 'debian', 'ubuntu', 'alpine', 'oracle', 'amazon', 'photon', 'suse', 'other',
]

export interface CveListItem {
  cve_id: string
  aliases: string[]
  severity: Severity
  cvss: number
  epss_probability: number
  impact_score: number
  fixable: boolean
  fixed_by: string | null
  affected_images: number
  affected_deployments: number
  first_seen: string | null
  published_on: string | null
  fix_available_since: string | null
  operating_system?: string | null
  origins: VulnOrigin[]
  has_priority: boolean
  priority_level: PriorityLevel | null
  priority_deadline: string | null
  component_names: string[]
  has_risk_acceptance: boolean
  risk_acceptance_status: RiskStatus | null
  risk_acceptance_id: string | null
  is_suppressed: boolean
  suppression_requested: boolean
  remediation_status?: string | null
  /** Who is affected in the visible scope: namespace team, platform team, both, or unknown. */
  responsibility?: CveResponsibility
  is_subscribed?: boolean
  /** StackRox no longer reports the CVE in the visible scope; served because of a visible remediation. */
  no_longer_affected?: boolean
  /** CISA Known Exploited Vulnerability (RHACS 5). null = unknown, never "safe". */
  is_kev?: boolean | null
  /** CISA: used in known ransomware campaigns (RHACS 5). null = unknown. */
  known_ransomware_campaign?: boolean | null
}

export enum SuppressionStatus {
  requested = 'requested',
  approved = 'approved',
  rejected = 'rejected',
}

export type SuppressionType = 'component' | 'cve'

export type SuppressionScopeMode = 'all' | 'namespace'

export interface SuppressionScopeTarget {
  cluster_name: string
  namespace: string
}

export interface SuppressionScope {
  mode: SuppressionScopeMode
  targets: SuppressionScopeTarget[]
}

export interface SuppressionRule {
  id: string
  status: SuppressionStatus
  type: SuppressionType
  component_name: string | null
  version_pattern: string | null
  cve_id: string | null
  aliases: string[]
  reason: string
  reference_url: string | null
  review_comment: string | null
  created_at: string
  created_by: string
  created_by_name: string
  reviewed_by: string | null
  reviewed_by_name: string | null
  reviewed_at: string | null
  matched_cve_count: number
  scope: SuppressionScope | null
}

export type CveResponsibility = 'namespace' | 'platform' | 'mixed' | 'unknown'
export type TargetResponsibility = 'namespace' | 'platform' | 'unknown'

export interface AffectedDeployment {
  deployment_id: string
  deployment_name: string
  namespace: string
  cluster_name: string
  image_name: string
  image_id: string
  first_seen: string | null
  risk_acceptance_status?: RiskStatus | string | null
  remediation_status?: string | null
  is_suppressed?: boolean
  /** Owner of this deployment image; 'unknown' (rules unreadable) has no key and is not selectable. */
  responsibility?: TargetResponsibility
  responsibility_key?: string | null
  responsibility_deployment_name?: string | null
}

export interface AffectedComponent {
  component_name: string
  component_version: string
  fixable: boolean
  fixed_by: string | null
  // null for rows scanned before ACS 4.11.6
  origin?: VulnOrigin | null
}

export interface ComponentPlacement {
  image_name: string
  image_id: string
  component_name: string
  component_version: string
  source: string
  location: string | null
  embedded_in: string | null
  fixable: boolean
  fixed_by: string | null
  cves_at_location: number | null
}

// Severity/CVSS one feed assigns; the CVE-level values are the highest across feeds.
export interface CveOriginRating {
  origin: VulnOrigin | null
  severity: Severity
  cvss: number
  components: number
}

export interface CveReference {
  uri: string
  tags: string[]
}

export interface CvssMetricUrl {
  source: string
  url: string
}

export interface EscalationLocation {
  cluster_name: string
  namespace: string
  level: number
  triggered_at: string | null
  next_level: number | null
  next_level_at: string | null
  stopped_reason: 'risk_accepted' | 'suppressed' | null
}

export interface ContactLocation {
  cluster_name: string
  namespace: string
}

export interface CveDetail extends CveListItem {
  first_system_occurrence: string | null
  affected_deployments_list: AffectedDeployment[]
  components: AffectedComponent[]
  component_placements: ComponentPlacement[]
  escalation_locations: EscalationLocation[]
  origin_ratings: CveOriginRating[]
  contact_emails: string[]
  // Optional: older backends omit it. Email -> affected pairs within the request scope.
  contact_email_locations?: Record<string, ContactLocation[]>
  summary: string | null
  link: string | null
  references: CveReference[]
  cvss_metric_urls: CvssMetricUrl[]
  advisory_name: string | null
  advisory_link: string | null
  priority_reason: string | null
  priority_set_by_name: string | null
  priority_created_at: string | null
  risk_acceptance_requested_at: string | null
  risk_acceptance_reviewed_at: string | null
  // Optional: older backends omit it. Visible requested/approved acceptances, approved first.
  active_risk_acceptances?: CveRiskAcceptanceSummary[]
  escalation_level1_at: string | null
  escalation_level2_at: string | null
  escalation_level3_at: string | null
  escalation_level1_expected: string | null
  escalation_level2_expected: string | null
  escalation_level3_expected: string | null
  /** True when the AI impact analysis is configured (optional for older backends). */
  impact_analysis_enabled?: boolean
}

/** Neutral image label (A, B, ...) used in the model payload instead of the image name. */
export interface ImpactAnalysisImage {
  label: string
  image_id: string
  image_name: string
}

export interface ImpactAnalysisFinding {
  image_label: string
  component_name: string | null
  component_version: string | null
  fixable: boolean
  fixed_by: string | null
}

/** RHACS findings of one deployment plus the exact JSON object sent to the model. */
export interface ImpactAnalysisPreview {
  cve_id: string
  deployment_id: string
  deployment_name: string
  namespace: string
  cluster_name: string
  severity: Severity
  cvss: number
  epss_probability: number
  is_kev: boolean | null
  images: ImpactAnalysisImage[]
  findings: ImpactAnalysisFinding[]
  transmitted: Record<string, unknown>
  context_chars: number
  max_context_chars: number
}

/** AI-generated text sections; always rendered as plain text. */
export interface ImpactAnalysisSections {
  summary: string
  impacts: string[]
  prerequisites: string[]
  recommendations: string[]
  open_questions: string[]
}

export interface ImpactAnalysisResult extends ImpactAnalysisPreview {
  analysis: ImpactAnalysisSections
  duration_ms: number
}

export interface EscalationContext {
  cluster_name: string
  namespace: string
  level: number
}

export type CommentContentSegment =
  | { type: 'text'; text: string }
  | { type: 'mention'; user_id: string; username: string; display_name: string }

// Wire form sent when creating/editing a comment (no derived display_name).
export type CommentInputSegment =
  | { type: 'text'; text: string }
  | { type: 'mention'; user_id: string; username: string }

export type CommentInput = { content: CommentInputSegment[] }

export interface CveComment {
  id: string
  cve_id: string
  user_id: string
  username: string
  display_name: string
  message: string
  // Enriched structured content; null for legacy rows never backfilled.
  content?: CommentContentSegment[] | null
  created_at: string
  updated_at: string | null
  is_sec_team: boolean
  // Only populated for sec-team users on comments scoped to an active escalation.
  escalation_context?: EscalationContext | null
}

export interface RiskAcceptance {
  id: string
  cve_id: string
  aliases: string[]
  status: RiskStatus
  justification: string
  scope: RiskScope
  expires_at: string | null
  created_at: string
  created_by: string
  created_by_name: string
  reviewed_by: string | null
  reviewed_by_name: string | null
  reviewed_at: string | null
  assigned_to: string | null
  assigned_to_name: string | null
  comment_count: number
}

export type RiskScopeMode = 'all' | 'namespace' | 'image' | 'deployment'

export interface RiskScopeTarget {
  cluster_name: string
  namespace: string
  image_name?: string | null
  deployment_id?: string | null
}

export interface RiskScope {
  mode: RiskScopeMode
  targets: RiskScopeTarget[]
}

export interface CveRiskAcceptanceSummary {
  id: string
  status: RiskStatus
  created_by: string
  created_by_name: string
  scope: RiskScope
}

export type MyCommentKind = 'cve' | 'risk_acceptance' | 'escalation'

// One row per thread the current user commented in (GET /comments/mine).
// thread_available: the comment thread can be read. detail_available: the
// CVE/RA detail page will load. For CVEs both follow the CVE detail visibility
// rule, so a CVE that left the user's namespaces has neither.
export interface MyCommentThread {
  kind: MyCommentKind
  cve_id: string
  aliases: string[]
  risk_acceptance_id: string | null
  escalation_context: EscalationContext | null
  my_comment_count: number
  my_last_comment_id: string
  my_last_comment_at: string
  my_last_message: string
  my_last_content: CommentContentSegment[] | null
  replies_since: number
  last_reply_at: string | null
  last_reply_by_name: string | null
  thread_available: boolean
  detail_available: boolean
  detail_link: string | null
}

export interface RiskComment {
  id: string
  risk_acceptance_id: string
  user_id: string
  username: string
  display_name: string
  message: string
  content?: CommentContentSegment[] | null
  created_at: string
  is_sec_team: boolean
}

export interface CvePriority {
  id: string
  cve_id: string
  aliases: string[]
  priority: PriorityLevel
  reason: string
  set_by: string
  set_by_name: string
  deadline: string | null
  created_at: string
  updated_at: string
}

export interface AppNotification {
  id: string
  type: NotificationType
  title: string
  message: string
  link: string | null
  read: boolean
  created_at: string
}

export interface UserNamespace {
  namespace: string
  cluster_name: string
}

export interface User {
  id: string
  username: string
  full_name: string | null
  display_name: string
  email: string
  role: UserRole
  is_sec_team: boolean
  onboarding_completed: boolean
  namespaces: UserNamespace[]
}

export interface EscalationRule {
  severity_min: number
  epss_threshold: number
  days_to_level1: number
  days_to_level2: number
  days_to_level3: number
  days_to_level1_after_fix_available?: number | null
  days_to_level2_after_fix_available?: number | null
  days_to_level3_after_fix_available?: number | null
}

export interface GlobalSettings {
  id: string
  min_cvss_score: number
  min_epss_score: number
  escalation_rules: EscalationRule[]
  escalation_warning_days: number
  fix_overdue_threshold_days: number
  digest_day: number
  management_email: string
  updated_by: string | null
  updated_at: string
}

export interface BadgeToken {
  id: string
  created_by: string
  namespace: string | null
  cluster_name: string | null
  token: string
  label: string
  created_at: string
  badge_url: string
  scope_namespaces: [string, string][] | null
}

export interface SeverityCount {
  severity: Severity
  count: number
}

export interface NamespaceCveCount {
  namespace: string
  count: number
  critical: number
  important: number
  moderate: number
  low: number
  unknown: number
  cluster_count: number
}

export interface CveTrendPoint {
  date: string
  critical: number
  important: number
  moderate: number
  low: number
}

export interface DashboardData {
  stat_total_cves: number
  stat_escalations: number
  stat_upcoming_escalations: number
  stat_fixable_critical_cves: number
  stat_open_risk_acceptances: number
  stat_fix_overdue_cves: number
  stat_in_remediation: number
  /** Current visible CVEs flagged CISA KEV / known ransomware (same set as the kev_only / ransomware_only list). */
  stat_kev_cves: number
  stat_ransomware_cves: number
  fix_overdue_threshold_days: number
  severity_distribution: SeverityCount[]
  cves_per_namespace: NamespaceCveCount[]
  priority_cves: CveListItem[]
  high_epss_cves: CveListItem[]
  cve_trend: CveTrendPoint[]
  epss_matrix: EpssMatrixPoint[]
  cluster_heatmap: ClusterHeatmapRow[]
  aging_distribution: AgingBucket[]
  risk_acceptance_pipeline: RiskAcceptancePipeline
  fixability_breakdown: FixabilityCount
  cve_history: CveHistoryPoint[]
  mttr_by_severity: MttrSeverity[]
  fix_first_cves: CveListItem[]
  fix_first_excluded: FixFirstExcluded
}

export interface FixFirstExcluded {
  risk_accepted: number
  below_threshold: number
}

export interface EpssMatrixPoint {
  cve_id: string
  aliases: string[]
  cvss: number
  epss: number
  severity: Severity
  fixable: boolean
  is_kev: boolean | null
  known_ransomware_campaign: boolean | null
}

export interface ClusterHeatmapRow {
  cluster: string
  unknown: number
  low: number
  moderate: number
  important: number
  critical: number
  total: number
}

export interface AgingBucket {
  bucket: string
  count: number
}

export interface MttrSeverity {
  severity: Severity
  avg_days: number
  count: number
}

export interface RiskAcceptancePipeline {
  requested: number
  approved: number
  rejected: number
  expired: number
}

export interface FixabilityCount {
  fixable: number
  unfixable: number
}

export interface CveHistoryPoint {
  date: string
  critical: number
  important: number
  moderate: number
  low: number
  unknown: number
}

export interface ThresholdInfo {
  min_cvss_score: number
  min_epss_score: number
}

export interface ThresholdPreview {
  total_cves: number
  visible_cves: number
  hidden_cves: number
}


export interface Escalation {
  id: string
  cve_id: string
  aliases: string[]
  namespace: string
  cluster_name: string
  level: number
  triggered_at: string
  notified: boolean
}

export interface UpcomingEscalation {
  cve_id: string
  aliases: string[]
  severity: number
  epss_probability: number
  current_age_days: number
  next_level: number
  days_until_escalation: number
}

export interface ActiveEscalationRow {
  id: string
  cve_id: string
  aliases: string[]
  namespace: string
  cluster_name: string
  level: number
  triggered_at: string
  notified: boolean
  contacted: boolean | null
  severity: number | null
  cvss: number | null
  epss_probability: number | null
  remediation_status: string | null
  remediation_assignee_name: string | null
  remediation_target_date: string | null
  /** Platform-team remediations of the same pair, sorted by key. */
  platform_remediations: { responsibility_key: string; status: string }[]
}

export interface ContactCounts {
  needs_action: number
  contacted: number
}

export interface ActiveSearchResponse {
  items: ActiveEscalationRow[]
  total: number
  page: number
  page_size: number
  contact_counts: ContactCounts | null
}

export interface UpcomingSearchResponse {
  items: UpcomingEscalation[]
  total: number
  page: number
  page_size: number
}

export interface AuditEntry {
  id: string
  user_id: string | null
  username: string | null
  display_name: string | null
  action: string
  entity_type: string
  entity_id: string | null
  details: Record<string, unknown>
  created_at: string
}

export enum RemediationStatus {
  open = 'open',
  in_progress = 'in_progress',
  resolved = 'resolved',
  verified = 'verified',
  wont_fix = 'wont_fix',
}

export interface RemediationItem {
  id: string
  cve_id: string
  aliases: string[]
  namespace: string
  cluster_name: string
  responsibility_key: string
  responsibility: 'namespace' | 'platform'
  /** Deployment name of the platform rule; null for namespace work or a deleted rule. */
  responsibility_deployment_name: string | null
  status: RemediationStatus
  assigned_to: string | null
  assigned_to_name: string | null
  created_by: string
  created_by_name: string
  resolved_by: string | null
  resolved_by_name: string | null
  target_date: string | null
  notes: string | null
  wont_fix_reason: string | null
  auto_resolved: boolean
  resolved_at: string | null
  verified_at: string | null
  created_at: string
  updated_at: string
  is_overdue: boolean
}

export interface RemediationStats {
  open: number
  in_progress: number
  resolved: number
  verified: number
  wont_fix: number
  overdue: number
}

export interface FixRollupCve {
  cve_id: string
  aliases: string[]
  severity: Severity
  cvss: number
  epss_probability: number
  fixable: boolean
  /** Highest comparable fix version. */
  fixed_by: string | null
  /** All reported fix versions, highest first; non-comparable values last. */
  fix_candidates: string[]
  has_priority: boolean
  /** CISA Known Exploited Vulnerability (RHACS 5). null = unknown, never "safe". */
  is_kev?: boolean | null
  /** CISA: used in known ransomware campaigns (RHACS 5). null = unknown. */
  known_ransomware_campaign?: boolean | null
}

export interface FixRollupImage {
  image_id: string
  image_name: string
}

/** One installed component version and what upgrading it fixes (GET /cves/fixes). */
export interface FixRollupItem {
  component_name: string
  component_version: string
  operating_system: string
  target_version: string | null
  fix_versions: string[]
  /** Some fix version could not be ordered; show fix_versions instead of trusting target_version. */
  target_uncertain: boolean
  total_cves: number
  fixable_cves: number
  prioritized_cves: number
  critical_cves: number
  max_severity: Severity
  max_cvss: number
  max_epss: number
  affected_images: number
  affected_deployments: number
  namespaces: string[]
  images: FixRollupImage[]
  cves: FixRollupCve[]
}

export interface FixRollupResponse {
  items: FixRollupItem[]
  total: number
  page: number
  page_size: number
  visible_cves: number
  unmapped_cves: number
}

export interface ImageCveGroup {
  image_name: string
  image_id: string
  total_cves: number
  critical_cves: number
  high_cves: number
  medium_cves: number
  low_cves: number
  max_cvss: number
  max_epss: number
  fixable_cves: number
  affected_deployments: number
  namespaces: string[]
  clusters: string[]
}

export interface ImageCveDetail {
  cve_id: string
  aliases: string[]
  severity: Severity
  cvss: number
  epss_probability: number
  impact_score: number
  fixable: boolean
  fixed_by: string | null
  affected_deployments: number
  first_seen: string | null
  published_on: string | null
  fix_available_since: string | null
  /** CISA Known Exploited Vulnerability (RHACS 5). null = unknown, never "safe". */
  is_kev?: boolean | null
  /** CISA: used in known ransomware campaigns (RHACS 5). null = unknown. */
  known_ransomware_campaign?: boolean | null
}

export interface Paginated<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

export interface ImageLayer {
  idx: number
  instruction: string
  value: string
}

export interface ImageCveTimelinePoint {
  month: string
  critical: number
  important: number
  moderate: number
  low: number
}

export interface ImageDetail {
  image_id: string
  name_fullname: string
  name_registry: string | null
  name_remote: string | null
  name_tag: string | null
  os: string | null
  created: string | null
  last_scanned: string | null
  last_updated: string | null
  docker_user: string | null
  risk_score: number
  top_cvss: number
  component_count: number
  cve_count: number
  fixable_cves: number
  critical_cves: number
  high_cves: number
  medium_cves: number
  low_cves: number
  layers: ImageLayer[]
  cve_timeline: ImageCveTimelinePoint[]
  cves: ImageCveDetail[]
}

export interface Namespace {
  namespace: string
  cluster_name: string
}

export interface ResponsibilityWorkload {
  cluster_name: string
  namespace: string
  deployment_id: string
  deployment_name: string
  repositories: string[]
}

export interface ResponsibilityRule {
  id: string
  responsibility_key: string
  cluster_name: string
  namespace: string
  deployment_id: string
  deployment_name: string
  repositories: string[]
  version: number
  created_by_name: string | null
  created_at: string
  updated_at: string
  /** The deployment no longer exists in the current StackRox inventory. */
  deployment_missing: boolean
  /** Confirmed repositories the deployment no longer runs (all of them when the deployment is gone). */
  missing_repositories: string[]
}

export interface RepositorySuggestion {
  repository: string
  deployment_count: number
}

/** `new`: no rule yet, `extend`: rule without this repository, `assigned`: rule already contains it. */
export type RepositoryPreviewStatus = 'new' | 'extend' | 'assigned'

export interface RepositoryPreviewItem extends ResponsibilityWorkload {
  status: RepositoryPreviewStatus
  rule_id: string | null
  rule_version: number | null
}

export interface RepositoryPreview {
  repository: string
  items: RepositoryPreviewItem[]
}

export interface BulkAssignTarget {
  cluster_name: string
  namespace: string
  deployment_id: string
  rule_id: string | null
  rule_version: number | null
}

export interface BulkAssignResult {
  created: number
  extended: number
  unchanged: number
}
