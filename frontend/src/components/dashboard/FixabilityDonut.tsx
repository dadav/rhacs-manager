import { Card, CardBody } from "@patternfly/react-core";
import {
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
} from "recharts";
import { useTranslation } from "react-i18next";
import type { FixabilityCount } from "../../types";
import {
  FIXABLE_COLOR,
  UNFIXABLE_COLOR,
  chartTooltipStyle,
  chartTooltipWrapperStyle,
} from "../../tokens";
import { formatCount } from "../../utils/format";
import { ChartLegend } from "../charts/ChartLegend";
import { ChartCardTitle } from "./ChartCardTitle";

interface FixabilityDonutProps {
  data: FixabilityCount;
  onSegmentClick: (fixable: boolean) => void;
}

export function FixabilityDonut({ data, onSegmentClick }: FixabilityDonutProps) {
  const { t, i18n } = useTranslation();

  const pieData = [
    {
      name: t("dashboard.fixable"),
      value: data.fixable,
      fixable: true,
      color: FIXABLE_COLOR,
    },
    {
      name: t("dashboard.unfixable"),
      value: data.unfixable,
      fixable: false,
      color: UNFIXABLE_COLOR,
    },
  ];

  return (
    <Card style={{ height: "100%", overflow: "visible" }}>
      <ChartCardTitle
        title={t("dashboard.fixabilityBreakdown")}
        helpKey="dashboard.help.fixabilityBreakdown"
      />
      <CardBody>
        <div
          role="img"
          aria-label={`${t("dashboard.fixabilityBreakdown")}: ${pieData
            .map((d) => `${formatCount(d.value, i18n.language)} ${d.name}`)
            .join(", ")}`}
        >
        <ResponsiveContainer width="100%" height={200}>
          <PieChart accessibilityLayer={false}>
            <Pie
              rootTabIndex={-1}
              data={pieData}
              innerRadius={60}
              outerRadius={90}
              paddingAngle={2}
              dataKey="value"
              nameKey="name"
              style={{ cursor: "pointer" }}
              onClick={(_, index) => onSegmentClick(index === 0)}
            >
              {pieData.map((d) => (
                <Cell key={d.name} fill={d.color} />
              ))}
            </Pie>
            <Tooltip
              contentStyle={chartTooltipStyle}
              wrapperStyle={chartTooltipWrapperStyle}
              formatter={(value) => formatCount(Number(value), i18n.language)}
            />
          </PieChart>
        </ResponsiveContainer>
        </div>
        <ChartLegend
          ariaLabel={t("dashboard.fixabilityBreakdown")}
          items={pieData.map((d) => ({
            key: d.name,
            label: d.name,
            color: d.color,
            count: d.value,
            onSelect: () => onSegmentClick(d.fixable),
          }))}
        />
      </CardBody>
    </Card>
  );
}
