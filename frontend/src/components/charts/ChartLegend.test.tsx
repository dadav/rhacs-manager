import { describe, it, expect, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { ChartLegend } from './ChartLegend'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'de' } }),
}))

describe('ChartLegend', () => {
  it('renders a keyboard-operable button per item that runs its drilldown', () => {
    const onCritical = vi.fn()
    render(
      <ChartLegend
        ariaLabel="Severity"
        items={[
          { key: '4', label: 'Kritisch', color: '#c9190b', count: 1234, onSelect: onCritical },
          { key: '3', label: 'Hoch', color: '#ec7a08', count: 5, onSelect: vi.fn() },
        ]}
      />,
    )

    const button = screen.getByRole('button', { name: /Kritisch/ })
    expect(button).toHaveTextContent('1.234')
    fireEvent.click(button)
    expect(onCritical).toHaveBeenCalledTimes(1)
    expect(screen.getAllByRole('button')).toHaveLength(2)
  })

  it('renders plain text items when there is no drilldown', () => {
    render(<ChartLegend ariaLabel="Severity" items={[{ key: '0', label: 'Unbekannt', color: '#8a8d90' }]} />)

    expect(screen.queryByRole('button')).toBeNull()
    expect(screen.getByRole('list', { name: 'Severity' })).toHaveTextContent('Unbekannt')
  })
})
