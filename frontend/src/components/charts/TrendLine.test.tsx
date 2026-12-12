import { cloneElement, type ReactElement } from 'react'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../../i18n'
import { TrendLine } from './TrendLine'

// Fixed container size so Recharts lays out real areas and tooltip positions in jsdom.
vi.mock('recharts', async importOriginal => {
  const actual = await importOriginal<typeof import('recharts')>()
  return {
    ...actual,
    ResponsiveContainer: ({ children }: { children: ReactElement<{ width: number; height: number }> }) =>
      cloneElement(children, { width: 600, height: 220 }),
  }
})

const DAYS = [
  { date: '2026-12-01', critical: 4, important: 10, moderate: 2500, low: 1 },
  { date: '2026-12-02', critical: 0, important: 9, moderate: 2400, low: 0 },
]

async function press(surface: Element, key: string) {
  await act(async () => { fireEvent.keyDown(surface, { key }) })
}

function yTicks(container: HTMLElement): number[] {
  return [...container.querySelectorAll('.recharts-yAxis-tick-labels .recharts-cartesian-axis-tick-value')]
    .map(node => Number((node.textContent ?? '').replace(/[,.]/g, '')))
}

beforeEach(async () => { await i18n.changeLanguage('en') })
afterEach(cleanup)

describe('TrendLine', () => {
  it('announces the empty state with its title for screen readers', () => {
    render(<TrendLine data={[]} />)
    expect(screen.getByRole('group', { name: 'CVE totals over time' })).toHaveTextContent('No data available')
    expect(screen.queryByRole('application')).not.toBeInTheDocument()
  })

  it('moves between days with the arrow keys and announces date and values', async () => {
    const { container } = render(<TrendLine data={DAYS} />)
    expect(screen.getByRole('group', { name: 'CVE totals over time' })).toBeInTheDocument()
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
    expect(container.querySelectorAll('.recharts-area')).toHaveLength(4)

    const surface = screen.getByRole('application', {
      name: 'CVE totals over time. Use the left and right arrow keys to move between dates.',
    })
    await act(async () => { surface.focus() })
    let status = await screen.findByRole('status')
    expect(status).toHaveAttribute('aria-live', 'assertive')
    expect(status).toHaveTextContent('12/1/2026')
    expect(status).toHaveTextContent('Medium: 2,500')
    expect(status).not.toHaveTextContent('Total')

    await press(surface, 'ArrowRight')
    status = screen.getByRole('status')
    expect(status).toHaveTextContent('12/2/2026')
    expect(status).toHaveTextContent('Critical: 0')

    await press(surface, 'ArrowLeft')
    expect(screen.getByRole('status')).toHaveTextContent('12/1/2026')
  })

  it('announces German dates and numbers', async () => {
    await i18n.changeLanguage('de')
    render(<TrendLine data={DAYS} />)
    const surface = screen.getByRole('application', {
      name: 'CVE-Bestand über Zeit. Pfeiltaste links oder rechts wechselt zwischen den Zeitpunkten.',
    })
    await act(async () => { surface.focus() })
    const status = await screen.findByRole('status')
    expect(status).toHaveTextContent('1.12.2026')
    expect(status).toHaveTextContent('2.500')
  })

  it('isolates the critical series so its small values get their own Y-axis scale', async () => {
    const { container } = render(<TrendLine data={DAYS} />)
    expect(Math.max(...yTicks(container))).toBeGreaterThanOrEqual(2500)

    for (const name of ['High', 'Medium', 'Low']) {
      fireEvent.click(screen.getByRole('button', { name }))
    }
    expect(screen.getByRole('button', { name: 'Critical' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: 'Medium' })).toHaveAttribute('aria-pressed', 'false')
    expect(Math.max(...yTicks(container))).toBe(4)
    expect(container.querySelectorAll('.recharts-area')).toHaveLength(1)

    const surface = screen.getByRole('application')
    await act(async () => { surface.focus() })
    const status = await screen.findByRole('status')
    expect(status).toHaveTextContent('Critical: 4')
    expect(status).not.toHaveTextContent('Medium')
    expect(status).not.toHaveTextContent('Total')
  })

  it('shows a hint when every series is hidden and restores all series with show all', () => {
    const { container } = render(<TrendLine data={DAYS} />)
    const showAll = screen.getByRole('button', { name: 'Show all: CVE totals over time' })
    expect(showAll).toBeDisabled()

    for (const name of ['Critical', 'High', 'Medium', 'Low']) {
      fireEvent.click(screen.getByRole('button', { name }))
    }
    expect(screen.getByRole('group', { name: 'CVE totals over time' }))
      .toHaveTextContent('All series are hidden. Select a severity in the legend.')
    expect(screen.queryByRole('application')).not.toBeInTheDocument()
    expect(showAll).toBeEnabled()

    fireEvent.click(showAll)
    expect(container.querySelectorAll('.recharts-area')).toHaveLength(4)
    expect(showAll).toBeDisabled()
    for (const name of ['Critical', 'High', 'Medium', 'Low']) {
      expect(screen.getByRole('button', { name })).toHaveAttribute('aria-pressed', 'true')
    }
  })

  it('toggles a hidden series back on with a second click', () => {
    render(<TrendLine data={DAYS} />)
    const medium = screen.getByRole('button', { name: 'Medium' })
    fireEvent.click(medium)
    expect(medium).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(medium)
    expect(medium).toHaveAttribute('aria-pressed', 'true')
  })

  it('keeps the selection when new data arrives', () => {
    const { container, rerender } = render(<TrendLine data={DAYS} />)
    fireEvent.click(screen.getByRole('button', { name: 'Medium' }))
    rerender(<TrendLine data={[...DAYS, { date: '2026-12-03', critical: 7, important: 8, moderate: 2300, low: 0 }]} />)
    expect(screen.getByRole('button', { name: 'Medium' })).toHaveAttribute('aria-pressed', 'false')
    expect(Math.max(...yTicks(container))).toBeLessThan(100)
  })

  it('keeps an isolated zero-only severity as a chart with zero tooltip values', async () => {
    render(<TrendLine data={DAYS.map(row => ({ ...row, critical: 0 }))} />)
    for (const name of ['High', 'Medium', 'Low']) {
      fireEvent.click(screen.getByRole('button', { name }))
    }
    expect(screen.getByRole('button', { name: 'Critical' })).toHaveAttribute('aria-pressed', 'true')
    const surface = screen.getByRole('application')
    await act(async () => { surface.focus() })
    const status = await screen.findByRole('status')
    expect(status).toHaveTextContent('Critical: 0')
    expect(status).not.toHaveTextContent('Medium')
    expect(status).not.toHaveTextContent('Total')
  })
})
