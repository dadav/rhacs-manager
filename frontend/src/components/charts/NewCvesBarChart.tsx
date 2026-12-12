import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { useTranslation } from 'react-i18next'
import type { CveTrendPoint } from '../../types'
import {
  chartTooltipWrapperStyle, TREND_SEVERITY_KEYS, TREND_SEVERITY_COLORS, TREND_SEVERITY_LABEL_KEY,
} from '../../tokens'
import { formatCount, formatDayMonth } from '../../utils/format'
import { ChartPlaceholder } from './ChartPlaceholder'
import { TrendLegend } from './TrendLegend'
import { TrendTooltip } from './TrendTooltip'
import { useTrendSeriesSelection } from './useTrendSeriesSelection'

const PLOT_HEIGHT = 220

// Weekly newly discovered CVEs, stacked by severity. Hidden series drop out of
// the stack and the Y-axis domain (Recharts default includeHidden=false).
export function NewCvesBarChart({ data }: { data: CveTrendPoint[] }) {
  const { t, i18n } = useTranslation()
  const selection = useTrendSeriesSelection()
  const title = t('dashboard.trend')
  const formatWeek = (value: string) => formatDayMonth(value, i18n.language)
  const hasData = data.some(row => TREND_SEVERITY_KEYS.some(key => row[key] > 0))

  if (!hasData) {
    return (
      <div role="group" aria-label={title}>
        <ChartPlaceholder height={PLOT_HEIGHT}>{t('dashboard.trendEmpty')}</ChartPlaceholder>
      </div>
    )
  }

  return (
    <div role="group" aria-label={title}>
      <TrendLegend title={title} selection={selection} />
      {selection.visibleKeys.length === 0 ? (
        <ChartPlaceholder height={PLOT_HEIGHT}>{t('dashboard.trendAllHidden')}</ChartPlaceholder>
      ) : (
        <ResponsiveContainer width="100%" height={PLOT_HEIGHT}>
          <BarChart
            accessibilityLayer
            aria-label={t('dashboard.chartKeyboardLabel', { title })}
            data={data}
            margin={{ top: 4, right: 20, left: 0, bottom: 4 }}
          >
            <CartesianGrid vertical={false} strokeDasharray="3 3" stroke="var(--pf-t--global--border--color--default, #d2d2d2)" />
            <XAxis dataKey="date" tick={{ fontSize: 10, fill: 'currentColor' }} tickFormatter={formatWeek} />
            <YAxis tick={{ fontSize: 10, fill: 'currentColor' }} allowDecimals={false} tickFormatter={(value: number) => formatCount(value, i18n.language)} />
            <Tooltip
              wrapperStyle={chartTooltipWrapperStyle}
              content={({ active, label }) => {
                const row = data.find(point => point.date === label)
                if (!active || !row) return null
                return (
                  <TrendTooltip
                    title={t('dashboard.trendWeekOf', { date: formatWeek(row.date) })}
                    row={row}
                    visibleKeys={selection.visibleKeys}
                    showTotal
                  />
                )
              }}
            />
            {TREND_SEVERITY_KEYS.map(key => (
              <Bar
                key={key}
                dataKey={key}
                stackId="severity"
                name={t(TREND_SEVERITY_LABEL_KEY[key])}
                fill={TREND_SEVERITY_COLORS[key]}
                hide={!selection.isVisible(key)}
              />
            ))}
          </BarChart>
        </ResponsiveContainer>
      )}
    </div>
  )
}
