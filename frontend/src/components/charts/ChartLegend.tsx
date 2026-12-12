import { useTranslation } from 'react-i18next'
import { formatCount } from '../../utils/format'

interface ChartLegendItemBase {
  key: string
  label: string
  color: string
  count?: number
}

// A toggle state (`pressed`) is only valid together with an action.
export type ChartLegendItem = ChartLegendItemBase & (
  | { onSelect?: undefined; pressed?: undefined }
  // When set, the item is a button: a drilldown like the chart segment, or a
  // series toggle when `pressed` is given (rendered as aria-pressed).
  | { onSelect: () => void; pressed?: boolean }
)

interface Props {
  items: ChartLegendItem[]
  ariaLabel: string
  // 'top' left-aligns the legend above a chart instead of centering it below.
  placement?: 'bottom' | 'top'
}

function swatchStyle(item: ChartLegendItem) {
  // Hidden series keep their hue as a hollow swatch next to the struck-through label.
  return item.pressed === false
    ? { border: `2px solid ${item.color}`, boxSizing: 'border-box' as const }
    : { backgroundColor: item.color }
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
            <span className="chart-legend__swatch" style={swatchStyle(item)} aria-hidden="true" />
            <span className="chart-legend__label">{item.label}</span>
            {item.count !== undefined && (
              <span className="chart-legend__count">{formatCount(item.count, i18n.language)}</span>
            )}
          </>
        )
        return (
          <li key={item.key}>
            {item.onSelect ? (
              <button type="button" className="chart-legend__item" aria-pressed={item.pressed} onClick={item.onSelect}>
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
