import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from 'recharts'
import { useTranslation } from 'react-i18next'
import { Severity } from '../../types'
import { CHART_SEVERITY_COLORS, chartTooltipStyle, chartTooltipWrapperStyle } from '../../tokens'
import { formatCount } from '../../utils/format'
import { ChartLegend } from './ChartLegend'

interface Props {
  data: { severity: Severity; count: number }[]
  onSegmentClick?: (severity: Severity) => void
}

export function SeverityDonut({ data, onSegmentClick }: Props) {
  const { t, i18n } = useTranslation()

  const labels: Record<number, string> = {
    [Severity.CRITICAL]: t('severity.4'),
    [Severity.IMPORTANT]: t('severity.3'),
    [Severity.MODERATE]: t('severity.2'),
    [Severity.LOW]: t('severity.1'),
    [Severity.UNKNOWN]: t('severity.0'),
  }

  const chartData = data
    .filter(d => d.count > 0)
    .sort((a, b) => b.severity - a.severity)
    .map(d => ({
      name: labels[d.severity] ?? t('severity.0'),
      value: d.count,
      color: CHART_SEVERITY_COLORS[d.severity] ?? CHART_SEVERITY_COLORS[Severity.UNKNOWN],
      severity: d.severity,
    }))

  if (!chartData.length) {
    return (
      <div style={{ height: 200, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--pf-t--global--text--color--subtle)' }}>
        {t('common.noData')}
      </div>
    )
  }

  const summary = chartData.map(d => `${formatCount(d.value, i18n.language)} ${d.name}`).join(', ')

  return (
    <div>
    <div role="img" aria-label={`${t('dashboard.severityDistribution')}: ${summary}`}>
    <ResponsiveContainer width="100%" height={200}>
      <PieChart accessibilityLayer={false}>
        <Pie
          rootTabIndex={-1}
          data={chartData}
          cx="50%"
          cy="50%"
          innerRadius={60}
          outerRadius={90}
          paddingAngle={2}
          dataKey="value"
          style={onSegmentClick ? { cursor: 'pointer' } : undefined}
          onClick={onSegmentClick ? (_data, index) => {
            onSegmentClick(chartData[index].severity)
          } : undefined}
        >
          {chartData.map((entry, i) => (
            <Cell key={i} fill={entry.color} />
          ))}
        </Pie>
        <Tooltip
          formatter={(val, name) => [formatCount(Number(val), i18n.language), name]}
          contentStyle={chartTooltipStyle}
          wrapperStyle={chartTooltipWrapperStyle}
        />
      </PieChart>
    </ResponsiveContainer>
    </div>
    <ChartLegend
      ariaLabel={t('dashboard.severityDistribution')}
      items={chartData.map(d => ({
        key: String(d.severity),
        label: d.name,
        color: d.color,
        count: d.value,
        onSelect: onSegmentClick ? () => onSegmentClick(d.severity) : undefined,
      }))}
    />
    </div>
  )
}
