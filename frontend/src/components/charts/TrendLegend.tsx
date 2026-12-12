import { Button } from '@patternfly/react-core'
import { useTranslation } from 'react-i18next'
import { TREND_LEGEND_ORDER, TREND_SEVERITY_COLORS, TREND_SEVERITY_LABEL_KEY } from '../../tokens'
import { ChartLegend } from './ChartLegend'
import type { TrendSeriesSelection } from './useTrendSeriesSelection'

interface Props {
  // Chart title: names the legend list and the "show all" button.
  title: string
  selection: TrendSeriesSelection
}

// Severity legend above the severity trend charts, critical first like every
// other dashboard severity legend. Each item toggles its series on or off.
export function TrendLegend({ title, selection }: Props) {
  const { t } = useTranslation()
  const allVisible = selection.visibleKeys.length === TREND_LEGEND_ORDER.length
  return (
    <div className="trend-legend">
      <ChartLegend
        placement="top"
        ariaLabel={title}
        items={TREND_LEGEND_ORDER.map(key => ({
          key,
          label: t(TREND_SEVERITY_LABEL_KEY[key]),
          color: TREND_SEVERITY_COLORS[key],
          pressed: selection.isVisible(key),
          onSelect: () => selection.toggle(key),
        }))}
      />
      <Button
        variant="link"
        size="sm"
        isDisabled={allVisible}
        aria-label={t('dashboard.trendShowAllLabel', { title })}
        onClick={selection.showAll}
      >
        {t('dashboard.trendShowAll')}
      </Button>
    </div>
  )
}
