import { CveAliasBadges } from '../common/CveAliasBadges'
import { ThreatSignalLabels } from '../common/ThreatSignalLabels'
import {
  Card,
  CardBody,
  EmptyState,
  EmptyStateBody,
  Label,
} from "@patternfly/react-core";
import { Table, Thead, Tbody, Tr, Th, Td } from "@patternfly/react-table";
import { Link } from "react-router";
import { useScopedLink } from "../../hooks/useScope";
import { useTranslation } from "react-i18next";
import type { CveListItem, FixFirstExcluded } from "../../types";
import { SeverityBadge } from "../common/SeverityBadge";
import { EpssBadge } from "../common/EpssBadge";
import { formatCount } from "../../utils/format";
import { ChartCardTitle } from "./ChartCardTitle";

interface FixFirstListProps {
  data: CveListItem[];
  excluded: FixFirstExcluded;
}

// Explains an empty list: visible CVEs exist, but every one was left out.
function FixFirstEmpty({ excluded }: { excluded: FixFirstExcluded }) {
  const { t } = useTranslation();
  return (
    <EmptyState>
      <EmptyStateBody>
        <p>{t("dashboard.fixFirstEmpty")}</p>
        {excluded.below_threshold > 0 && (
          <p>
            {t("dashboard.fixFirstExcludedBelowThreshold", {
              count: excluded.below_threshold,
            })}
          </p>
        )}
        {excluded.risk_accepted > 0 && (
          <p>
            {t("dashboard.fixFirstExcludedRiskAccepted", {
              count: excluded.risk_accepted,
            })}
          </p>
        )}
      </EmptyStateBody>
    </EmptyState>
  );
}

export function FixFirstList({ data, excluded }: FixFirstListProps) {
  const scopedLink = useScopedLink();
  const { t, i18n } = useTranslation();

  if (data.length === 0) {
    return (
      <Card>
        <ChartCardTitle
          title={t("dashboard.fixFirst")}
          helpKey="dashboard.help.fixFirst"
        />
        <CardBody>
          <FixFirstEmpty excluded={excluded} />
        </CardBody>
      </Card>
    );
  }

  return (
    <Card>
      <ChartCardTitle
        title={t("dashboard.fixFirst")}
        helpKey="dashboard.help.fixFirst"
      />
      <CardBody>
        <div style={{ overflowX: "auto" }}>
          <Table variant="compact">
            <Thead>
              <Tr>
                <Th>CVE</Th>
                <Th modifier="wrap">{t("dashboard.fixFirstSeverity")}</Th>
                <Th>EPSS</Th>
                <Th modifier="wrap" style={{ textAlign: "right" }}>
                  {t("dashboard.fixFirstDeployments")}
                </Th>
                <Th modifier="wrap">{t("dashboard.fixFirstFix")}</Th>
              </Tr>
            </Thead>
            <Tbody>
              {data.map((cve) => (
                <Tr key={cve.cve_id}>
                  <Td dataLabel="CVE">
                    <Link
                      to={scopedLink(`/vulnerabilities/${cve.cve_id}`)}
                      style={{ fontWeight: 700 }}
                    >
                      {cve.cve_id}<CveAliasBadges aliases={cve.aliases} />
                    </Link>
                    <ThreatSignalLabels isKev={cve.is_kev} knownRansomwareCampaign={cve.known_ransomware_campaign} />
                    {cve.has_priority && (
                      <span className="prio-badge" style={{ marginLeft: 8 }}>
                        PRIO
                      </span>
                    )}
                  </Td>
                  <Td dataLabel={t("dashboard.fixFirstSeverity")}>
                    <SeverityBadge severity={cve.severity} />
                  </Td>
                  <Td dataLabel="EPSS">
                    <EpssBadge value={cve.epss_probability} />
                  </Td>
                  <Td
                    dataLabel={t("dashboard.fixFirstDeployments")}
                    style={{ textAlign: "right" }}
                  >
                    {formatCount(cve.affected_deployments, i18n.language)}
                  </Td>
                  <Td dataLabel={t("dashboard.fixFirstFix")}>
                    {cve.fixable ? (
                      <Label color="green" isCompact>
                        {t("dashboard.fixFirstFixAvailable")}
                      </Label>
                    ) : (
                      <Label color="grey" isCompact>
                        {t("dashboard.fixFirstNoFix")}
                      </Label>
                    )}
                  </Td>
                </Tr>
              ))}
            </Tbody>
          </Table>
        </div>
      </CardBody>
    </Card>
  );
}
