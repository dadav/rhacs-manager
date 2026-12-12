import { useId } from 'react'
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { useTranslation } from 'react-i18next'
import type { ImageCveTimelinePoint } from '../../types'
import {
  chartTooltipWrapperStyle, CHART_GRID_STROKE, CHART_TICK_FILL, TREND_SEVERITY_COLORS, TREND_SEVERITY_KEYS,
  TREND_SEVERITY_LABEL_KEY,
} from '../../tokens'
import { formatCount, formatMonthYear } from '../../utils/format'
import { ChartPlaceholder } from './ChartPlaceholder'
import { TrendLegend } from './TrendLegend'
import { TrendTooltip } from './TrendTooltip'
import { useTrendSeriesSelection } from './useTrendSeriesSelection'

const PLOT_HEIGHT = 240

interface Props {
  data: ImageCveTimelinePoint[]
}

// Monthly CVE discoveries of one image, stacked by severity. Hidden series drop
// out of the stack and the Y-axis domain (Recharts default includeHidden=false).
export function ImageCveTimeline({ data }: Props) {
  const { t, i18n } = useTranslation()
  const selection = useTrendSeriesSelection()
  const gradientPrefix = `imgTimeline-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`
  const title = t('imageDetail.cveTimeline')

  if (!data.length) {
    return (
      <div role="group" aria-label={title}>
        <ChartPlaceholder height={PLOT_HEIGHT}>{t('imageDetail.noTimelineData')}</ChartPlaceholder>
      </div>
    )
  }

  return (
    <div role="group" aria-label={title}>
      <p className="trend-legend__hint">{t('imageDetail.timelineHint')}</p>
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
                  <stop offset="5%" stopColor={TREND_SEVERITY_COLORS[key]} stopOpacity={0.35} />
                  <stop offset="95%" stopColor={TREND_SEVERITY_COLORS[key]} stopOpacity={0.02} />
                </linearGradient>
              ))}
            </defs>
            <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID_STROKE} />
            <XAxis
              dataKey="month"
              tick={{ fontSize: 10, fill: CHART_TICK_FILL }}
              tickFormatter={(month: string) => formatMonthYear(month, i18n.language, 'short')}
            />
            <YAxis
              tick={{ fontSize: 10, fill: CHART_TICK_FILL }}
              allowDecimals={false}
              tickFormatter={(value: number) => formatCount(value, i18n.language)}
            />
            <Tooltip
              wrapperStyle={chartTooltipWrapperStyle}
              content={({ active, label }) => {
                const row = data.find(point => point.month === label)
                if (!active || !row) return null
                return (
                  <TrendTooltip
                    title={formatMonthYear(row.month, i18n.language, 'long')}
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
                stackId="severity"
                hide={!selection.isVisible(key)}
              />
            ))}
          </AreaChart>
        </ResponsiveContainer>
      )}
    </div>
  )
}
