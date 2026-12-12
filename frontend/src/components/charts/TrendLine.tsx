import { useId } from 'react'
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { useTranslation } from 'react-i18next'
import type { CveTrendPoint } from '../../types'
import { chartTooltipWrapperStyle, TREND_SEVERITY_KEYS, TREND_SEVERITY_COLORS, TREND_SEVERITY_LABEL_KEY } from '../../tokens'
import { formatCount, formatDate, formatDayMonth } from '../../utils/format'
import { ChartPlaceholder } from './ChartPlaceholder'
import { TrendLegend } from './TrendLegend'
import { TrendTooltip } from './TrendTooltip'
import { useTrendSeriesSelection } from './useTrendSeriesSelection'

const PLOT_HEIGHT = 220

interface Props {
  data: CveTrendPoint[]
}

// Unstacked daily CVE totals per severity. Hidden series drop out of the
// Y-axis domain (Recharts default includeHidden=false), so a small series
// can be read on its own scale.
export function TrendLine({ data }: Props) {
  const { t, i18n } = useTranslation()
  const selection = useTrendSeriesSelection()
  const gradientPrefix = `trendGradient-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`
  const title = t('dashboard.cveHistory')

  if (!data.length) {
    return (
      <div role="group" aria-label={title}>
        <ChartPlaceholder height={PLOT_HEIGHT}>{t('common.noData')}</ChartPlaceholder>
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
          <AreaChart
            accessibilityLayer
            aria-label={t('dashboard.chartKeyboardLabel', { title })}
            data={data}
            margin={{ top: 4, right: 20, left: 0, bottom: 4 }}
          >
            <defs>
              {TREND_SEVERITY_KEYS.map(key => (
                <linearGradient key={key} id={`${gradientPrefix}-${key}`} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor={TREND_SEVERITY_COLORS[key]} stopOpacity={0.3} />
                  <stop offset="95%" stopColor={TREND_SEVERITY_COLORS[key]} stopOpacity={0} />
                </linearGradient>
              ))}
            </defs>
            <CartesianGrid strokeDasharray="3 3" stroke="var(--pf-t--global--border--color--default, #d2d2d2)" />
            <XAxis
              dataKey="date"
              tick={{ fontSize: 10, fill: 'currentColor' }}
              tickFormatter={d => formatDayMonth(d, i18n.language)}
            />
            <YAxis tick={{ fontSize: 10, fill: 'currentColor' }} allowDecimals={false} tickFormatter={(value: number) => formatCount(value, i18n.language)} />
            <Tooltip
              wrapperStyle={chartTooltipWrapperStyle}
              content={({ active, label }) => {
                const row = data.find(point => point.date === label)
                if (!active || !row) return null
                return (
                  <TrendTooltip
                    title={formatDate(`${row.date}T00:00:00`, i18n.language)}
                    row={row}
                    visibleKeys={selection.visibleKeys}
                  />
                )
              }}
            />
            {TREND_SEVERITY_KEYS.map(key => (
              <Area
                key={key}
                type="monotone"
                dataKey={key}
                name={t(TREND_SEVERITY_LABEL_KEY[key])}
                stroke={TREND_SEVERITY_COLORS[key]}
                fill={`url(#${gradientPrefix}-${key})`}
                strokeWidth={1.5}
                hide={!selection.isVisible(key)}
              />
            ))}
          </AreaChart>
        </ResponsiveContainer>
      )}
    </div>
  )
}
