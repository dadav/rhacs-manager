import { useTranslation } from 'react-i18next'
import { formatCount } from '../../utils/format'

export interface ChartLegendItem {
  key: string
  label: string
  color: string
  count?: number
  // When set, the item is a button with the same drilldown as the chart segment.
  onSelect?: () => void
}

interface Props {
  items: ChartLegendItem[]
  ariaLabel: string
  // 'top' left-aligns the legend above a chart instead of centering it below.
  placement?: 'bottom' | 'top'
}

// HTML legend below a chart: labels in regular text color (Recharts colors
// legend text with the series color, which fails contrast for light hues) and
// keyboard-operable drilldowns for charts whose segments are click-only.
export function ChartLegend({ items, ariaLabel, placement = 'bottom' }: Props) {
  const { i18n } = useTranslation()
  return (
    <ul className={placement === 'top' ? 'chart-legend chart-legend--top' : 'chart-legend'} aria-label={ariaLabel}>
      {items.map(item => {
        const content = (
          <>
            <span className="chart-legend__swatch" style={{ backgroundColor: item.color }} aria-hidden="true" />
            <span>{item.label}</span>
            {item.count !== undefined && (
              <span className="chart-legend__count">{formatCount(item.count, i18n.language)}</span>
            )}
          </>
        )
        return (
          <li key={item.key}>
            {item.onSelect ? (
              <button type="button" className="chart-legend__item" onClick={item.onSelect}>
                {content}
              </button>
            ) : (
              <span className="chart-legend__item">{content}</span>
            )}
          </li>
        )
      })}
    </ul>
  )
}
