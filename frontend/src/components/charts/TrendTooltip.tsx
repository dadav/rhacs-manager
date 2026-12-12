import { useTranslation } from 'react-i18next'
import { chartTooltipStyle, TREND_LEGEND_ORDER, TREND_SEVERITY_COLORS, TREND_SEVERITY_LABEL_KEY } from '../../tokens'
import { formatCount } from '../../utils/format'
import type { TrendSeverityKey } from './useTrendSeriesSelection'

interface Props {
  title: string
  // Only the four severity counts are read, so dashboard days and image months both fit.
  row: Record<TrendSeverityKey, number>
  // Visible severities in legend order; hidden series are left out entirely.
  visibleKeys: TrendSeverityKey[]
  showTotal?: boolean
}

// Tooltip body for the severity trend charts: visible severities in legend
// order (critical first), localized counts, and optionally their total.
// The history chart omits the total: it plots no Unknown series, so a sum of
// the plotted severities would not match the dashboard CVE total.
// With some series hidden the total covers only the visible series and is
// labeled accordingly.
// It is also the live region that announces the data point reached with the
// arrow keys (Recharts accessibility layer), like Recharts' default tooltip.
export function TrendTooltip({ title, row, visibleKeys, showTotal = false }: Props) {
  const { t, i18n } = useTranslation()
  const total = visibleKeys.reduce((sum, key) => sum + row[key], 0)
  const totalLabel = visibleKeys.length === TREND_LEGEND_ORDER.length
    ? t('dashboard.trendTotal')
    : t('dashboard.trendVisibleTotal')
  return (
    <div className="chart-tooltip" style={chartTooltipStyle} role="status" aria-live="assertive" aria-atomic="true">
      <div>{title}</div>
      {visibleKeys.map(key => (
        <div key={key} className="chart-tooltip__row">
          <span className="chart-legend__swatch" style={{ backgroundColor: TREND_SEVERITY_COLORS[key] }} aria-hidden="true" />
          <span>{t(TREND_SEVERITY_LABEL_KEY[key])}: {formatCount(row[key], i18n.language)}</span>
        </div>
      ))}
      {showTotal && <strong>{totalLabel}: {formatCount(total, i18n.language)}</strong>}
    </div>
  )
}
