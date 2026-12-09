import { cloneElement, type ReactElement } from 'react'
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CHART_SEVERITY_COLORS } from '../../tokens'
import { NamespaceBreakdown } from './NamespaceBreakdown'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}))

vi.mock('recharts', async importOriginal => {
  const actual = await importOriginal<typeof import('recharts')>()
  return {
    ...actual,
    ResponsiveContainer: ({ children }: { children: ReactElement<{ width: number; height: number }> }) =>
      cloneElement(children, { width: 600, height: 300 }),
  }
})

afterEach(cleanup)

const row = (namespace: string, counts: { critical?: number; important?: number; moderate?: number; low?: number }) => ({
  namespace,
  count: Object.values(counts).reduce((sum, value) => sum + value, 0),
  critical: 0, important: 0, moderate: 0, low: 0, unknown: 0,
  ...counts,
  cluster_count: 1,
})

describe('NamespaceBreakdown', () => {
  it('lists present severities critical first with the shared chart colors', () => {
    render(
      <MemoryRouter>
        <NamespaceBreakdown
          data={[row('payments', { low: 3, critical: 1 }), row('billing', { important: 2 })]}
          onBarClick={() => {}}
          namespaceHref={ns => `/vulnerabilities?ns=${ns}`}
        />
      </MemoryRouter>,
    )
    const items = [...screen.getByRole('list', { name: 'dashboard.cvesPerNamespace' }).querySelectorAll('li')]
    expect(items.map(item => item.textContent)).toEqual(['severity.4', 'severity.3', 'severity.1'])
    const swatches = items.map(item => (item.querySelector('.chart-legend__swatch') as HTMLElement).style.backgroundColor)
    const toRgb = (hex: string) => {
      const n = parseInt(hex.slice(1), 16)
      return `rgb(${n >> 16}, ${(n >> 8) & 255}, ${n & 255})`
    }
    expect(swatches).toEqual([CHART_SEVERITY_COLORS[4], CHART_SEVERITY_COLORS[3], CHART_SEVERITY_COLORS[1]].map(toRgb))
  })
})
