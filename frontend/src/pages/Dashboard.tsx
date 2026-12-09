import {
  Badge,
  Button,
  Card,
  CardBody,
  EmptyState,
  EmptyStateBody,
  Grid,
  GridItem,
  PageSection,
  Popover,
  Title,
} from "@patternfly/react-core";
import { OutlinedQuestionCircleIcon, SearchIcon } from "@patternfly/react-icons";
import { getErrorMessage } from "../utils/errors";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router";
import { useDashboard } from "../api/dashboard";
import { useAuth } from "../hooks/useAuth";
import { useScope, buildScopedTo } from "../hooks/useScope";
import { CVSS_ZONE_THRESHOLD, EPSS_ZONE_THRESHOLD, EpssRiskMatrix } from "../components/charts/EpssRiskMatrix";
import { SeverityDonut } from "../components/charts/SeverityDonut";
import { NewCvesBarChart } from "../components/charts/NewCvesBarChart";
import { TrendLine } from "../components/charts/TrendLine";
import { STAT_TEXT_COLORS, STATUS_COLORS } from "../tokens";

import { StatCard } from "../components/dashboard/StatCard";
import { ChartCardTitle } from "../components/dashboard/ChartCardTitle";
import { ClusterHeatmap } from "../components/dashboard/ClusterHeatmap";
import { MttrChart } from "../components/dashboard/MttrChart";
import { AgingDistribution } from "../components/dashboard/AgingDistribution";
import { NamespaceBreakdown } from "../components/dashboard/NamespaceBreakdown";
import { FixabilityDonut } from "../components/dashboard/FixabilityDonut";
import { FixFirstList } from "../components/dashboard/FixFirstList";
import { PriorityCveAlert } from "../components/dashboard/PriorityCveAlert";
import { DashboardSkeleton } from "../components/dashboard/DashboardSkeleton";
import { ThresholdNotice } from "../components/common/ThresholdNotice";

const statLinkStyle = {
  textDecoration: "none" as const,
  display: "block" as const,
  height: "100%" as const,
  cursor: "pointer" as const,
};

export function Dashboard() {
  const { t } = useTranslation();
  const { isSecTeam } = useAuth();
  const navigate = useNavigate();
  const { scopeParams, scopeSearchString } = useScope();
  const scopedLink = (to: string) => buildScopedTo(to, scopeSearchString);
  const { data, isLoading, error } = useDashboard(scopeParams);

  if (isLoading) return <DashboardSkeleton />;

  if (error)
    return (
      <PageSection>
        <EmptyState>
          <EmptyStateBody>
            {t("common.error")}: {getErrorMessage(error)}
          </EmptyStateBody>
        </EmptyState>
      </PageSection>
    );

  if (!data) return null;

  const header = (
    <>
      <PageSection variant="default">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Title headingLevel="h1" size="xl">
            {t("dashboard.title")}
          </Title>
          <Popover
            headerContent={t('dashboard.whatIs')}
            bodyContent={
              <div style={{ fontSize: 13, lineHeight: 1.6 }}>
                <p style={{ margin: '0 0 8px' }}>
                  {t('dashboard.helpBody1')}
                </p>
                <p style={{ margin: '0 0 8px' }}>
                  <strong>{t('dashboard.helpBody2Charts')}</strong> - {t('dashboard.helpBody2ChartsDesc')}<br />
                  <strong>{t('dashboard.helpBody2Stats')}</strong> - {t('dashboard.helpBody2StatsDesc')}<br />
                  <strong>{t('dashboard.helpBody2Priority')}</strong> - {t('dashboard.helpBody2PriorityDesc')}
                </p>
                <p style={{ margin: 0 }}>
                  {t('dashboard.helpBody3')}
                </p>
              </div>
            }
            position="right"
          >
            <Button variant="plain" aria-label={t('dashboard.helpLabel')} style={{ padding: '4px 6px' }}>
              <OutlinedQuestionCircleIcon style={{ color: 'var(--pf-t--global--text--color--subtle)' }} />
            </Button>
          </Popover>
        </div>
      </PageSection>
      <ThresholdNotice />
    </>
  );

  if (data.stat_total_cves === 0) {
    return (
      <>
        {header}
        <PageSection variant="default" isFilled>
          <EmptyState titleText={t("dashboard.noCves")} icon={SearchIcon}>
            <EmptyStateBody>{t("dashboard.noCvesHint")}</EmptyStateBody>
          </EmptyState>
        </PageSection>
      </>
    );
  }

  return (
    <>
      {header}

      <PageSection variant="default" isFilled>
        <Grid hasGutter>
          {/* Priority / high-EPSS alerts (action-first, above the stats) */}
          {data.priority_cves.length > 0 && (
            <GridItem span={12}>
              <PriorityCveAlert variant="priority" cves={data.priority_cves} />
            </GridItem>
          )}
          {data.high_epss_cves.length > 0 && (
            <GridItem span={12}>
              <PriorityCveAlert variant="high-epss" cves={data.high_epss_cves} />
            </GridItem>
          )}

          {/* Stat cards */}
          <GridItem span={6} xl={3}>
            <Link to={scopedLink("/vulnerabilities")} style={statLinkStyle}>
              <StatCard
                label={t("dashboard.totalCves")}
                value={data.stat_total_cves}
                accentClass="stat-card--info"
              />
            </Link>
          </GridItem>
          <GridItem span={6} xl={3}>
            <Link
              to={scopedLink("/vulnerabilities?severity=4&fixable=true")}
              style={statLinkStyle}
            >
              <StatCard
                label={t("dashboard.fixableCriticalCves")}
                value={data.stat_fixable_critical_cves}
                color={STAT_TEXT_COLORS.danger}
                accentClass="stat-card--danger"
              />
            </Link>
          </GridItem>
          <GridItem span={6} xl={3}>
            <Link to={scopedLink("/escalations")} style={statLinkStyle}>
              <StatCard
                label={t("dashboard.escalations")}
                value={data.stat_escalations}
                color={data.stat_escalations > 0 ? STAT_TEXT_COLORS.warning : undefined}
                subtitle={
                  data.stat_upcoming_escalations > 0
                    ? `${data.stat_upcoming_escalations} ${t("dashboard.upcoming")}`
                    : undefined
                }
                accentClass="stat-card--warning"
              />
            </Link>
          </GridItem>
          <GridItem span={6} xl={3}>
            <Link
              to={scopedLink("/risk-acceptances?status=requested")}
              style={statLinkStyle}
            >
              <StatCard
                label={t("dashboard.openRiskAcceptances")}
                value={data.stat_open_risk_acceptances}
                color={
                  data.stat_open_risk_acceptances > 0 ? STAT_TEXT_COLORS.warning : undefined
                }
                accentClass="stat-card--warning"
              />
            </Link>
          </GridItem>
          <GridItem span={6} xl={3}>
            <Link
              to={scopedLink("/vulnerabilities?fix_overdue=true")}
              style={statLinkStyle}
            >
              <StatCard
                label={t("dashboard.fixOverdue", {
                  days: data.fix_overdue_threshold_days,
                })}
                value={data.stat_fix_overdue_cves}
                color={data.stat_fix_overdue_cves > 0 ? STAT_TEXT_COLORS.danger : undefined}
                accentClass="stat-card--danger"
              />
            </Link>
          </GridItem>
          <GridItem span={6} xl={3}>
            <Link
              to={scopedLink("/vulnerabilities?remediation_status=in_progress")}
              style={statLinkStyle}
            >
              <StatCard
                label={t("dashboard.inRemediation")}
                value={data.stat_in_remediation}
                color={data.stat_in_remediation > 0 ? STAT_TEXT_COLORS.info : undefined}
                accentClass="stat-card--info"
              />
            </Link>
          </GridItem>
          <GridItem span={6} xl={3}>
            <Link
              to={scopedLink("/vulnerabilities?kev_only=1")}
              style={statLinkStyle}
            >
              <StatCard
                label={t("dashboard.kevCves")}
                value={data.stat_kev_cves}
                color={data.stat_kev_cves > 0 ? STAT_TEXT_COLORS.danger : undefined}
                accentClass="stat-card--danger"
              />
            </Link>
          </GridItem>
          <GridItem span={6} xl={3}>
            <Link
              to={scopedLink("/vulnerabilities?ransomware_only=1")}
              style={statLinkStyle}
            >
              <StatCard
                label={t("dashboard.ransomwareCves")}
                value={data.stat_ransomware_cves}
                color={data.stat_ransomware_cves > 0 ? STAT_TEXT_COLORS.danger : undefined}
                accentClass="stat-card--danger"
              />
            </Link>
          </GridItem>

          {/* Fix these first (actionable ranked list for ops teams) */}
          {(data.fix_first_cves.length > 0 ||
            data.fix_first_excluded.risk_accepted > 0 ||
            data.fix_first_excluded.below_threshold > 0) && (
            <GridItem span={12}>
              <FixFirstList
                data={data.fix_first_cves}
                excluded={data.fix_first_excluded}
              />
            </GridItem>
          )}

          {/* EPSS Risk Matrix */}
          {data.epss_matrix.length > 0 && (
            <GridItem span={12} xl={isSecTeam ? 8 : 12}>
              <Card>
                <ChartCardTitle
                  title={t("dashboard.epssMatrix")}
                  helpKey="dashboard.help.epssMatrix"
                />
                <CardBody>
                  <EpssRiskMatrix
                    data={data.epss_matrix}
                    onDotClick={(cveId) =>
                      navigate(scopedLink(`/vulnerabilities/${cveId}`))
                    }
                    criticalZoneHref={scopedLink(
                      `/vulnerabilities?cvss_min=${CVSS_ZONE_THRESHOLD}&epss_min=${EPSS_ZONE_THRESHOLD}&sort_by=epss_probability&sort_desc=1`,
                    )}
                    allCvesHref={scopedLink("/vulnerabilities?sort_by=epss_probability&sort_desc=1")}
                  />
                </CardBody>
              </Card>
            </GridItem>
          )}

          {/* Risk Acceptance Pipeline (sec team only) */}
          {isSecTeam && (
            <GridItem span={12} xl={4}>
              <Card style={{ height: "100%" }}>
                <ChartCardTitle
                  title={t("dashboard.pipeline")}
                  helpKey="dashboard.help.pipeline"
                >
                  <Link to={scopedLink("/risk-acceptances")} style={{ fontSize: 12 }}>
                    {t("dashboard.viewAll")}
                  </Link>
                </ChartCardTitle>
                <CardBody>
                  {(
                    ["requested", "approved", "rejected", "expired"] as const
                  ).map((status) => {
                    const labels: Record<string, string> = {
                      requested: t("status.requested"),
                      approved: t("status.approved"),
                      rejected: t("status.rejected"),
                      expired: t("status.expired"),
                    };
                    return (
                      <Link
                        key={status}
                        to={scopedLink(`/risk-acceptances?status=${status}`)}
                        style={{
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                          padding: "8px 0",
                          borderBottom:
                            "1px solid var(--pf-t--global--border--color--default)",
                          color: "inherit",
                          textDecoration: "none",
                        }}
                      >
                        <span style={{ fontSize: 13 }}>{labels[status]}</span>
                        <Badge
                          style={{
                            background: STATUS_COLORS[status],
                            color: "#fff",
                            padding: "2px 8px",
                          }}
                        >
                          {data.risk_acceptance_pipeline[status]}
                        </Badge>
                      </Link>
                    );
                  })}
                </CardBody>
              </Card>
            </GridItem>
          )}

          {/* Severity Distribution */}
          <GridItem span={12} md={6}>
            <Card style={{ height: "100%", overflow: "visible" }}>
              <ChartCardTitle
                title={t("dashboard.severityDistribution")}
                helpKey="dashboard.help.severityDistribution"
              />
              <CardBody>
                <SeverityDonut
                  data={data.severity_distribution}
                  onSegmentClick={(severity) =>
                    navigate(scopedLink(`/vulnerabilities?severity=${severity}`))
                  }
                />
              </CardBody>
            </Card>
          </GridItem>

          {/* Fixability Donut */}
          {(data.fixability_breakdown.fixable > 0 ||
            data.fixability_breakdown.unfixable > 0) && (
            <GridItem span={12} md={6}>
              <FixabilityDonut
                data={data.fixability_breakdown}
                onSegmentClick={(fixable) =>
                  navigate(scopedLink(`/vulnerabilities?fixable=${fixable}`))
                }
              />
            </GridItem>
          )}

          {/* CVEs per Namespace */}
          {data.cves_per_namespace.length > 0 && (
            <GridItem span={12}>
              <NamespaceBreakdown
                data={data.cves_per_namespace}
                onBarClick={(namespace, severity) =>
                  navigate(
                    scopedLink(`/vulnerabilities?ns=${encodeURIComponent(namespace)}&severity=${severity}`),
                  )
                }
                namespaceHref={(namespace) =>
                  scopedLink(`/vulnerabilities?ns=${encodeURIComponent(namespace)}`)
                }
              />
            </GridItem>
          )}

          {/* Cluster Heatmap */}
          {data.cluster_heatmap.length > 0 && (
            <GridItem span={12}>
              <ClusterHeatmap
                data={data.cluster_heatmap}
                onClusterClick={(cluster) =>
                  navigate(
                    scopedLink(`/vulnerabilities?cluster=${encodeURIComponent(cluster)}`),
                  )
                }
                onCellClick={(cluster, severity) =>
                  navigate(
                    scopedLink(`/vulnerabilities?severity=${severity}&cluster=${encodeURIComponent(cluster)}`),
                  )
                }
              />
            </GridItem>
          )}

          {/* CVE Aging Distribution */}
          {data.aging_distribution.some((b) => b.count > 0) && (
            <GridItem span={12} lg={isSecTeam ? 6 : 12}>
              <AgingDistribution
                data={data.aging_distribution}
                onBucketClick={(ageMin, ageMax) => {
                  const params = new URLSearchParams();
                  params.set("age_min", String(ageMin));
                  if (ageMax !== undefined)
                    params.set("age_max", String(ageMax));
                  navigate(scopedLink(`/vulnerabilities?${params.toString()}`));
                }}
              />
            </GridItem>
          )}

          {/* MTTR by Severity (sec-team audit KPI only) */}
          {isSecTeam && (
            <GridItem span={12} lg={6}>
              <MttrChart data={data.mttr_by_severity} />
            </GridItem>
          )}

          {/* CVE totals over time (real trend from daily snapshots) */}
          <GridItem span={12}>
            <Card>
              <ChartCardTitle
                title={t("dashboard.cveHistory")}
                helpKey="dashboard.help.cveHistory"
              />
              <CardBody>
                {data.cve_history.length < 2 ? (
                  <EmptyState>
                    <EmptyStateBody>
                      {t("dashboard.historyEmpty")}
                    </EmptyStateBody>
                  </EmptyState>
                ) : (
                  <TrendLine data={data.cve_history} />
                )}
              </CardBody>
            </Card>
          </GridItem>

          {/* Newly discovered CVEs (first-seen histogram) */}
          <GridItem span={12}>
            <Card>
              <ChartCardTitle
                title={t("dashboard.trend")}
                helpKey="dashboard.help.trend"
              />
              <CardBody>
                <NewCvesBarChart data={data.cve_trend} />
              </CardBody>
            </Card>
          </GridItem>
        </Grid>
      </PageSection>
    </>
  );
}
