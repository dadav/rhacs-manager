import { Card, CardBody } from "@patternfly/react-core";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";
import type { NamespaceCveCount } from "../../types";
import {
  CHART_SEVERITY_COLORS,
  CHART_TICK_FILL,
  CHART_GRID_STROKE,
  chartTooltipStyle,
  chartTooltipWrapperStyle,
} from "../../tokens";
import { formatCount } from "../../utils/format";
import { ChartLegend } from "../charts/ChartLegend";
import { ChartCardTitle } from "./ChartCardTitle";

// Stack and legend order: critical first, like every other dashboard severity chart.
const SEVERITY_BARS = [
  { dataKey: "critical", severity: 4 },
  { dataKey: "important", severity: 3 },
  { dataKey: "moderate", severity: 2 },
  { dataKey: "low", severity: 1 },
  { dataKey: "unknown", severity: 0 },
] as const;

// Label column: at most 200px, never more than 40% of the chart, so bars keep
// most of the width on narrow screens. ~6.2px per character at fontSize 11.
const MAX_LABEL_WIDTH = 200;
const LABEL_SHARE = 0.4;
const LABEL_CHAR_WIDTH = 6.2;

function truncateLabel(value: string, maxChars: number): string {
  return value.length > maxChars ? `${value.slice(0, Math.max(maxChars - 1, 1))}…` : value;
}

interface NamespaceBreakdownProps {
  data: NamespaceCveCount[];
  onBarClick: (namespace: string, severity: number) => void;
  // Link for a namespace label (all severities); keyboard path to the drilldown.
  namespaceHref: (namespace: string) => string;
}

export function NamespaceBreakdown({
  data,
  onBarClick,
  namespaceHref,
}: NamespaceBreakdownProps) {
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const [chartWidth, setChartWidth] = useState(0);
  const labelWidth =
    chartWidth > 0
      ? Math.min(MAX_LABEL_WIDTH, Math.round(chartWidth * LABEL_SHARE))
      : MAX_LABEL_WIDTH;
  const labelMaxChars = Math.floor((labelWidth - 8) / LABEL_CHAR_WIDTH);
  const nsData = data.slice(0, 10);
  const hasMultiCluster = nsData.some((ns) => ns.cluster_count > 1);
  const barHeight = hasMultiCluster ? 48 : 40;

  const severityBars = SEVERITY_BARS.filter((bar) =>
    nsData.some((ns) => ns[bar.dataKey] > 0),
  );
  const severityRank = (dataKey: unknown) =>
    SEVERITY_BARS.findIndex((bar) => bar.dataKey === dataKey);

  return (
    <Card style={{ overflow: "visible" }}>
      <ChartCardTitle
        title={t("dashboard.cvesPerNamespace")}
        helpKey="dashboard.help.cvesPerNamespace"
      />
      <CardBody>
        <ResponsiveContainer
          width="100%"
          height={Math.max(120, nsData.length * barHeight + 20)}
          onResize={(width) => setChartWidth(width)}
        >
          <BarChart
            data={nsData}
            layout="vertical"
            margin={{ left: 10, right: 20, top: 5, bottom: 5 }}
            barSize={hasMultiCluster ? 20 : undefined}
          >
            <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID_STROKE} />
            <XAxis
              type="number"
              tick={{ fontSize: 10, fill: CHART_TICK_FILL }}
              tickFormatter={(value: number) => formatCount(value, i18n.language)}
              allowDecimals={false}
            />
            <YAxis
              type="category"
              dataKey="namespace"
              width={labelWidth}
              interval={0}
              tick={({
                x,
                y,
                payload,
              }: {
                x: string | number;
                y: string | number;
                payload: { value: string };
              }) => {
                const ns = nsData.find((n) => n.namespace === payload.value);
                const href = namespaceHref(payload.value);
                return (
                  <a
                    href={href}
                    className="chart-axis-link"
                    onClick={(event) => {
                      if (event.metaKey || event.ctrlKey || event.shiftKey) return;
                      event.preventDefault();
                      navigate(href);
                    }}
                  >
                  <text
                    x={x}
                    y={y}
                    textAnchor="end"
                    fontSize={11}
                    fill="currentColor"
                  >
                    <title>{payload.value}</title>
                    <tspan
                      x={x}
                      dy={ns && ns.cluster_count > 1 ? -6 : 4}
                    >
                      {truncateLabel(payload.value, labelMaxChars)}
                    </tspan>
                    {ns && ns.cluster_count > 1 && (
                      <tspan x={x} dy={14} fontSize={9} opacity={0.7}>
                        {ns.cluster_count} {t("common.cluster")}
                      </tspan>
                    )}
                  </text>
                  </a>
                );
              }}
            />
            <Tooltip
              contentStyle={chartTooltipStyle}
              wrapperStyle={chartTooltipWrapperStyle}
              itemSorter={(item) => severityRank(item.dataKey)}
              formatter={(value) => formatCount(Number(value), i18n.language)}
            />
            {severityBars.map((bar) => (
              <Bar
                key={bar.dataKey}
                dataKey={bar.dataKey}
                name={t(`severity.${bar.severity}`)}
                stackId="sev"
                fill={CHART_SEVERITY_COLORS[bar.severity]}
                isAnimationActive={false}
                style={{ cursor: "pointer" }}
                onClick={(entry) =>
                  onBarClick(
                    (entry as unknown as { namespace: string }).namespace,
                    bar.severity,
                  )
                }
              />
            ))}
          </BarChart>
        </ResponsiveContainer>
        <ChartLegend
          ariaLabel={t("dashboard.cvesPerNamespace")}
          items={severityBars.map((bar) => ({
            key: bar.dataKey,
            label: t(`severity.${bar.severity}`),
            color: CHART_SEVERITY_COLORS[bar.severity],
          }))}
        />
      </CardBody>
    </Card>
  );
}
