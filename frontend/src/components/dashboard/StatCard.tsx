import { Card, CardBody } from "@patternfly/react-core";
import { useTranslation } from "react-i18next";
import { STAT_TEXT_COLORS } from "../../tokens";
import { formatCount } from "../../utils/format";

interface StatCardProps {
  label: string;
  value: string | number;
  color?: string;
  subtitle?: string;
  accentClass?: string;
}

export function StatCard({
  label,
  value,
  color,
  subtitle,
  accentClass,
}: StatCardProps) {
  const { i18n } = useTranslation();
  const displayValue =
    typeof value === "number" ? formatCount(value, i18n.language) : value;
  return (
    <Card isCompact style={{ height: "100%" }} className={accentClass}>
      <CardBody
        style={{
          display: "flex",
          flexDirection: "column",
          justifyContent: "center",
        }}
      >
        <div
          style={{
            fontSize: 28,
            fontWeight: 700,
            color: color ?? "var(--pf-t--global--text--color--regular, #151515)",
            lineHeight: 1.2,
          }}
        >
          {displayValue}
        </div>
        <div
          className="stat-card-label"
          style={{
            fontSize: 13,
            marginTop: 4,
          }}
        >
          {label}
        </div>
        {subtitle && (
          <div
            style={{
              fontSize: 11,
              color: STAT_TEXT_COLORS.warning,
              marginTop: 4,
            }}
          >
            {subtitle}
          </div>
        )}
      </CardBody>
    </Card>
  );
}
