import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { useTranslation } from 'react-i18next'
import type { CveTrendPoint } from '../../types'
import {
  chartTooltipWrapperStyle, TREND_SEVERITY_KEYS, TREND_SEVERITY_COLORS, TREND_SEVERITY_LABEL_KEY,
} from '../../tokens'
import { formatCount, formatDayMonth } from '../../utils/format'
import { TrendLegend } from './TrendLegend'
import { TrendTooltip } from './TrendTooltip'

export function NewCvesBarChart({ data }: { data: CveTrendPoint[] }) {
  const { t, i18n } = useTranslation()
  const title = t('dashboard.trend')
  const formatWeek = (value: string) => formatDayMonth(value, i18n.language)
  const hasData = data.some(row => TREND_SEVERITY_KEYS.some(key => row[key] > 0))

  if (!hasData) {
    return (
      <div role="group" aria-label={title} style={{ height: 220, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--pf-t--global--text--color--subtle)', fontSize: 13 }}>
        {t('dashboard.trendEmpty')}
      </div>
    )
  }

  return (
    <div role="group" aria-label={title}>
      <TrendLegend ariaLabel={title} />
      <ResponsiveContainer width="100%" height={220}>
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
              return <TrendTooltip title={t('dashboard.trendWeekOf', { date: formatWeek(row.date) })} row={row} showTotal />
            }}
          />
          {TREND_SEVERITY_KEYS.map(key => (
            <Bar key={key} dataKey={key} stackId="severity" name={t(TREND_SEVERITY_LABEL_KEY[key])} fill={TREND_SEVERITY_COLORS[key]} />
          ))}
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}
