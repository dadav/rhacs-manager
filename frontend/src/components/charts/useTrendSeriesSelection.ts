import { useState } from 'react'
import { TREND_LEGEND_ORDER, TREND_SEVERITY_KEYS } from '../../tokens'

export type TrendSeverityKey = (typeof TREND_SEVERITY_KEYS)[number]

export interface TrendSeriesSelection {
  // Visible severities in legend order (critical first).
  visibleKeys: TrendSeverityKey[]
  isVisible: (key: TrendSeverityKey) => boolean
  toggle: (key: TrendSeverityKey) => void
  showAll: () => void
}

// Per-chart severity series selection. Component state only: it survives data
// refetches and resets on remount; all series start visible.
export function useTrendSeriesSelection(): TrendSeriesSelection {
  const [hidden, setHidden] = useState<ReadonlySet<TrendSeverityKey>>(() => new Set())

  function toggle(key: TrendSeverityKey) {
    setHidden(previous => {
      const next = new Set(previous)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  function showAll() {
    setHidden(new Set())
  }

  return {
    visibleKeys: TREND_LEGEND_ORDER.filter(key => !hidden.has(key)),
    isVisible: key => !hidden.has(key),
    toggle,
    showAll,
  }
}
