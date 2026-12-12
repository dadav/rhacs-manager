import { cloneElement, type ReactElement } from 'react'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../../i18n'
import { NewCvesBarChart } from './NewCvesBarChart'

// Fixed container size so Recharts lays out real bars and tooltip positions in jsdom.
vi.mock('recharts', async importOriginal => {
  const actual = await importOriginal<typeof import('recharts')>()
  return {
    ...actual,
    ResponsiveContainer: ({ children }: { children: ReactElement<{ width: number; height: number }> }) =>
      cloneElement(children, { width: 600, height: 220 }),
  }
})

const WEEKS = [
  { date: '2026-11-02', critical: 2, important: 3, moderate: 4, low: 5 },
  { date: '2026-11-09', critical: 0, important: 0, moderate: 0, low: 0 },
  { date: '2026-11-16', critical: 1, important: 0, moderate: 1200, low: 0 },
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

describe('NewCvesBarChart', () => {
  it('announces the empty state with its title for screen readers', () => {
    render(<NewCvesBarChart data={[{ date: '2026-11-09', critical: 0, important: 0, moderate: 0, low: 0 }]} />)
    const group = screen.getByRole('group', { name: 'Newly discovered CVEs (90 days)' })
    expect(group).toHaveTextContent('No newly discovered CVEs in this period.')
    expect(screen.queryByRole('application')).not.toBeInTheDocument()
  })

  it('renders weekly bars and the severity legend in a labelled group', () => {
    const { container } = render(<NewCvesBarChart data={WEEKS} />)
    expect(screen.getByRole('group', { name: 'Newly discovered CVEs (90 days)' })).toBeInTheDocument()
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
    expect(container.querySelectorAll('.recharts-bar')).toHaveLength(4)
    const labels = [...screen.getByRole('list', { name: 'Newly discovered CVEs (90 days)' }).querySelectorAll('li')]
      .map(node => node.textContent)
    expect(labels).toEqual(['Critical', 'High', 'Medium', 'Low'])
  })

  it('moves between weeks with the arrow keys and announces each week in a live region', async () => {
    render(<NewCvesBarChart data={WEEKS} />)
    const surface = screen.getByRole('application', {
      name: 'Newly discovered CVEs (90 days). Use the left and right arrow keys to move between dates.',
    })
    expect(surface).toHaveAttribute('tabindex', '0')
    expect(screen.queryByRole('status')).not.toBeInTheDocument()

    await act(async () => { surface.focus() })
    expect(surface).toHaveFocus()
    let status = await screen.findByRole('status')
    expect(status).toHaveAttribute('aria-live', 'assertive')
    expect(status).toHaveTextContent('Week of 02.11.')
    expect(status).toHaveTextContent('Total: 14')

    await press(surface, 'ArrowRight')
    status = screen.getByRole('status')
    expect(status).toHaveTextContent('Week of 09.11.')
    expect(status).toHaveTextContent('Critical: 0')
    expect(status).toHaveTextContent('Total: 0')

    await press(surface, 'ArrowRight')
    expect(screen.getByRole('status')).toHaveTextContent('Medium: 1,200')
    expect(screen.getByRole('status')).toHaveTextContent('Total: 1,201')

    await press(surface, 'ArrowLeft')
    expect(screen.getByRole('status')).toHaveTextContent('Week of 09.11.')
  })

  it('announces localized German values', async () => {
    await i18n.changeLanguage('de')
    render(<NewCvesBarChart data={WEEKS} />)
    const surface = screen.getByRole('application', {
      name: 'Neu entdeckte CVEs (90 Tage). Pfeiltaste links oder rechts wechselt zwischen den Zeitpunkten.',
    })
    await act(async () => { surface.focus() })
    await press(surface, 'ArrowRight')
    await press(surface, 'ArrowRight')
    const status = screen.getByRole('status')
    expect(status).toHaveTextContent('Woche ab 16.11.')
    expect(status).toHaveTextContent('Gesamt: 1.201')
  })

  it('stacks only visible series and totals only what is shown', async () => {
    const { container } = render(<NewCvesBarChart data={WEEKS} />)
    expect(Math.max(...yTicks(container))).toBeGreaterThanOrEqual(1201)

    fireEvent.click(screen.getByRole('button', { name: 'Medium' }))
    const ticks = yTicks(container)
    expect(Math.max(...ticks)).toBeGreaterThanOrEqual(10)
    expect(Math.max(...ticks)).toBeLessThan(20)
    expect(container.querySelectorAll('.recharts-bar')).toHaveLength(3)

    const surface = screen.getByRole('application')
    await act(async () => { surface.focus() })
    const status = await screen.findByRole('status')
    expect(status).toHaveTextContent('Week of 02.11.')
    expect(status).not.toHaveTextContent('Medium')
    expect(status).toHaveTextContent('Total of visible series: 10')
  })

  it('labels the partial total in German', async () => {
    await i18n.changeLanguage('de')
    render(<NewCvesBarChart data={WEEKS} />)
    fireEvent.click(screen.getByRole('button', { name: 'Kritisch' }))
    expect(screen.getByRole('button', { name: 'Alle anzeigen: Neu entdeckte CVEs (90 Tage)' })).toBeEnabled()
    const surface = screen.getByRole('application')
    await act(async () => { surface.focus() })
    expect(await screen.findByRole('status')).toHaveTextContent('Summe sichtbarer Serien: 12')
  })

  it('keeps selections of separate chart instances independent', () => {
    render(<><NewCvesBarChart data={WEEKS} /><NewCvesBarChart data={WEEKS} /></>)
    const [first, second] = screen.getAllByRole('button', { name: 'Low' })
    fireEvent.click(first)
    expect(first).toHaveAttribute('aria-pressed', 'false')
    expect(second).toHaveAttribute('aria-pressed', 'true')
  })

  it('keeps an isolated zero-only severity as a chart rather than a no-data state', async () => {
    render(<NewCvesBarChart data={WEEKS.map(row => ({ ...row, critical: 0 }))} />)
    for (const name of ['High', 'Medium', 'Low']) {
      fireEvent.click(screen.getByRole('button', { name }))
    }
    expect(screen.getByRole('button', { name: 'Critical' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.queryByText('No newly discovered CVEs in this period.')).not.toBeInTheDocument()
    const surface = screen.getByRole('application')
    await act(async () => { surface.focus() })
    const status = await screen.findByRole('status')
    expect(status).toHaveTextContent('Critical: 0')
    expect(status).not.toHaveTextContent('Medium')
    expect(status).toHaveTextContent('Total of visible series: 0')
  })
})
