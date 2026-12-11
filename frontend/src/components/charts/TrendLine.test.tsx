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
})
