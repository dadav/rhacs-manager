import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { useTranslation } from 'react-i18next'
import type { CveTrendPoint } from '../../types'
import { chartTooltipWrapperStyle, TREND_SEVERITY_KEYS, TREND_SEVERITY_COLORS, TREND_SEVERITY_LABEL_KEY } from '../../tokens'
import { formatCount, formatDate, formatDayMonth } from '../../utils/format'
import { TrendLegend } from './TrendLegend'
import { TrendTooltip } from './TrendTooltip'

interface Props {
  data: CveTrendPoint[]
}

export function TrendLine({ data }: Props) {
  const { t, i18n } = useTranslation()
  const title = t('dashboard.cveHistory')

  if (!data.length) {
    return (
      <div role="group" aria-label={title} style={{ height: 220, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--pf-t--global--text--color--subtle)', fontSize: 13 }}>
        {t('common.noData')}
      </div>
    )
  }

  return (
    <div role="group" aria-label={title}>
      <TrendLegend ariaLabel={title} />
      <ResponsiveContainer width="100%" height={220}>
        <AreaChart
          accessibilityLayer
          aria-label={t('dashboard.chartKeyboardLabel', { title })}
          data={data}
          margin={{ top: 4, right: 20, left: 0, bottom: 4 }}
        >
          <defs>
            {TREND_SEVERITY_KEYS.map(key => (
              <linearGradient key={key} id={`trendGradient-${key}`} x1="0" y1="0" x2="0" y2="1">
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
              return <TrendTooltip title={formatDate(`${row.date}T00:00:00`, i18n.language)} row={row} />
            }}
          />
          {TREND_SEVERITY_KEYS.map(key => (
            <Area
              key={key}
              type="monotone"
              dataKey={key}
              name={t(TREND_SEVERITY_LABEL_KEY[key])}
              stroke={TREND_SEVERITY_COLORS[key]}
              fill={`url(#trendGradient-${key})`}
              strokeWidth={1.5}
            />
          ))}
        </AreaChart>
      </ResponsiveContainer>
    </div>
  )
}
