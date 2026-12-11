import { useTranslation } from 'react-i18next'
import type { CveTrendPoint } from '../../types'
import {
  chartTooltipStyle, TREND_LEGEND_ORDER, TREND_SEVERITY_COLORS, TREND_SEVERITY_KEYS, TREND_SEVERITY_LABEL_KEY,
} from '../../tokens'
import { formatCount } from '../../utils/format'

// Tooltip body for the stacked severity trend charts: severities in legend
// order (critical first), localized counts, and optionally their total.
// The history chart omits the total: it plots no Unknown series, so a sum of
// the plotted severities would not match the dashboard CVE total.
// It is also the live region that announces the data point reached with the
// arrow keys (Recharts accessibility layer), like Recharts' default tooltip.
export function TrendTooltip({ title, row, showTotal = false }: { title: string; row: CveTrendPoint; showTotal?: boolean }) {
  const { t, i18n } = useTranslation()
  const total = TREND_SEVERITY_KEYS.reduce((sum, key) => sum + row[key], 0)
  return (
    <div className="chart-tooltip" style={chartTooltipStyle} role="status" aria-live="assertive" aria-atomic="true">
      <div>{title}</div>
      {TREND_LEGEND_ORDER.map(key => (
        <div key={key} className="chart-tooltip__row">
          <span className="chart-legend__swatch" style={{ backgroundColor: TREND_SEVERITY_COLORS[key] }} aria-hidden="true" />
          <span>{t(TREND_SEVERITY_LABEL_KEY[key])}: {formatCount(row[key], i18n.language)}</span>
        </div>
      ))}
      {showTotal && <strong>{t('dashboard.trendTotal')}: {formatCount(total, i18n.language)}</strong>}
    </div>
  )
}
