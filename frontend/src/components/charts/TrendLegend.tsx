import { useTranslation } from 'react-i18next'
import { TREND_LEGEND_ORDER, TREND_SEVERITY_COLORS, TREND_SEVERITY_LABEL_KEY } from '../../tokens'
import { ChartLegend } from './ChartLegend'

// Severity legend above the stacked trend charts, critical first like every
// other dashboard severity legend.
export function TrendLegend({ ariaLabel }: { ariaLabel: string }) {
  const { t } = useTranslation()
  return (
    <ChartLegend
      placement="top"
      ariaLabel={ariaLabel}
      items={TREND_LEGEND_ORDER.map(key => ({
        key,
        label: t(TREND_SEVERITY_LABEL_KEY[key]),
        color: TREND_SEVERITY_COLORS[key],
      }))}
    />
  )
}
