import { cloneElement, type ReactElement } from 'react'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../../i18n'
import { ImageCveTimeline } from './ImageCveTimeline'

// Fixed container size so Recharts lays out real areas and tooltip positions in jsdom.
vi.mock('recharts', async importOriginal => {
  const actual = await importOriginal<typeof import('recharts')>()
  return {
    ...actual,
    ResponsiveContainer: ({ children }: { children: ReactElement<{ width: number; height: number }> }) =>
      cloneElement(children, { width: 600, height: 240 }),
  }
})

const MONTHS = [
  { month: '2026-10-01', critical: 2, important: 1, moderate: 2500, low: 0 },
  { month: '2026-11-01', critical: 1, important: 0, moderate: 2400, low: 3 },
]

async function press(surface: Element, key: string) {
  await act(async () => { fireEvent.keyDown(surface, { key }) })
}

function yTicks(container: HTMLElement): number[] {
  return [...container.querySelectorAll('.recharts-yAxis-tick-labels .recharts-cartesian-axis-tick-value')]
    .map(node => Number((node.textContent ?? '').replace(/[,.]/g, '')))
}

function xTicks(container: HTMLElement): string[] {
  return [...container.querySelectorAll('.recharts-xAxis-tick-labels .recharts-cartesian-axis-tick-value')]
    .map(node => node.textContent ?? '')
}

beforeEach(async () => { await i18n.changeLanguage('en') })
afterEach(cleanup)

describe('ImageCveTimeline', () => {
  it('announces the empty state with its title', () => {
    render(<ImageCveTimeline data={[]} />)
    expect(screen.getByRole('group', { name: 'CVE Discovery Timeline' })).toHaveTextContent('No timeline data')
    expect(screen.queryByRole('application')).not.toBeInTheDocument()
  })

  it('renders a labelled group with usage hint, toggle legend and localized month ticks', () => {
    const { container } = render(<ImageCveTimeline data={MONTHS} />)
    const group = screen.getByRole('group', { name: 'CVE Discovery Timeline' })
    expect(group).toHaveTextContent('Click a severity in the legend to show or hide it.')
    const labels = [...screen.getByRole('list', { name: 'CVE Discovery Timeline' }).querySelectorAll('li')]
      .map(node => node.textContent)
    expect(labels).toEqual(['Critical', 'High', 'Medium', 'Low'])
    expect(container.querySelectorAll('.recharts-area')).toHaveLength(4)
    expect(xTicks(container)).toEqual(['Oct 26', 'Nov 26'])
  })

  it('isolates the critical series and announces only visible values without a total', async () => {
    const { container } = render(<ImageCveTimeline data={MONTHS} />)
    expect(Math.max(...yTicks(container))).toBeGreaterThanOrEqual(2503)

    for (const name of ['High', 'Medium', 'Low']) {
      fireEvent.click(screen.getByRole('button', { name }))
    }
    const isolatedMax = Math.max(...yTicks(container))
    expect(isolatedMax).toBeGreaterThanOrEqual(2)
    expect(isolatedMax).toBeLessThan(10)

    const surface = screen.getByRole('application', {
      name: 'CVE Discovery Timeline. Use the left and right arrow keys to move between dates.',
    })
    await act(async () => { surface.focus() })
    let status = await screen.findByRole('status')
    expect(status).toHaveTextContent('October 2026')
    expect(status).toHaveTextContent('Critical: 2')
    expect(status).not.toHaveTextContent('Medium')
    expect(status).not.toHaveTextContent('Total')

    await press(surface, 'ArrowRight')
    status = screen.getByRole('status')
    expect(status).toHaveTextContent('November 2026')
    expect(status).toHaveTextContent('Critical: 1')
    expect(status).not.toHaveTextContent('Total')
  })

  it('stacks the visible series on a reduced scale', () => {
    const { container } = render(<ImageCveTimeline data={MONTHS} />)
    fireEvent.click(screen.getByRole('button', { name: 'Medium' }))
    const max = Math.max(...yTicks(container))
    expect(max).toBeGreaterThanOrEqual(4)
    expect(max).toBeLessThan(10)
  })

  it('formats months and counts in German without shifting the month', async () => {
    await i18n.changeLanguage('de')
    const { container } = render(<ImageCveTimeline data={MONTHS} />)
    expect(xTicks(container)).toEqual(['Okt. 26', 'Nov. 26'])
    const surface = screen.getByRole('application')
    await act(async () => { surface.focus() })
    const status = await screen.findByRole('status')
    expect(status).toHaveTextContent('Oktober 2026')
    expect(status).toHaveTextContent('Mittel: 2.500')
    expect(status).not.toHaveTextContent('Gesamt')
  })

  it('keeps an isolated zero-only severity as a chart with zero tooltip values', async () => {
    render(<ImageCveTimeline data={MONTHS.map(row => ({ ...row, critical: 0 }))} />)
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
