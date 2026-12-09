import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { MemoryRouter } from 'react-router'
import { EpssMatrixTooltip, EpssRiskMatrix, isCriticalZone } from '../components/charts/EpssRiskMatrix'
import { Severity } from '../types'
import type { EpssMatrixPoint } from '../types'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { language: 'en', changeLanguage: vi.fn() },
  }),
}))

function point(fixable: boolean): EpssMatrixPoint {
  return { cve_id: 'CVE-2024-0001', aliases: [], cvss: 9.8, epss: 0.95, severity: Severity.CRITICAL, fixable, is_kev: null, known_ransomware_campaign: null }
}

describe('EpssMatrixTooltip', () => {
  it('shows positive threat labels and hides unknown or not flagged signals', () => {
    const data = { ...point(true), is_kev: true, known_ransomware_campaign: true }
    const { rerender } = render(<EpssMatrixTooltip active payload={[{ payload: data }]} />)
    expect(screen.getByText('threatSignals.kev.short')).toBeInTheDocument()
    expect(screen.getByText('threatSignals.ransomware.short')).toBeInTheDocument()

    rerender(<EpssMatrixTooltip active payload={[{ payload: { ...data, is_kev: false, known_ransomware_campaign: null } }]} />)
    expect(screen.queryByText('threatSignals.kev.short')).not.toBeInTheDocument()
    expect(screen.queryByText('threatSignals.ransomware.short')).not.toBeInTheDocument()
  })

  it('shows fixable for a fixable CVE', () => {
    render(<EpssMatrixTooltip active payload={[{ payload: point(true) }]} />)
    expect(screen.getByText('CVE-2024-0001')).toBeInTheDocument()
    expect(screen.getByText('dashboard.fixable')).toBeInTheDocument()
    expect(screen.queryByText('dashboard.unfixable')).not.toBeInTheDocument()
  })

  it('shows not fixable for an unfixable CVE', () => {
    render(<EpssMatrixTooltip active payload={[{ payload: point(false) }]} />)
    expect(screen.getByText('dashboard.unfixable')).toBeInTheDocument()
    expect(screen.queryByText('dashboard.fixable')).not.toBeInTheDocument()
  })

  it('renders nothing when inactive', () => {
    const { container } = render(<EpssMatrixTooltip active={false} payload={[{ payload: point(true) }]} />)
    expect(container).toBeEmptyDOMElement()
  })
})

describe('EpssRiskMatrix keyboard path', () => {
  it('offers CVE list links instead of tab stops on dots', () => {
    render(
      <MemoryRouter>
        <EpssRiskMatrix data={[point(true)]} criticalZoneHref="/vulnerabilities?cvss_min=7" allCvesHref="/vulnerabilities" />
      </MemoryRouter>,
    )
    expect(screen.getByRole('link', { name: 'epssMatrix.showCriticalZone' })).toHaveAttribute('href', '/vulnerabilities?cvss_min=7')
    expect(screen.getByRole('link', { name: 'epssMatrix.showAllByEpss' })).toHaveAttribute('href', '/vulnerabilities')
  })

  it('hides the critical zone link when no point is in that zone', () => {
    render(
      <MemoryRouter>
        <EpssRiskMatrix data={[{ ...point(true), epss: 0.01 }]} criticalZoneHref="/x" allCvesHref="/y" />
      </MemoryRouter>,
    )
    expect(screen.queryByRole('link', { name: 'epssMatrix.showCriticalZone' })).not.toBeInTheDocument()
  })

  it('puts boundary points in the critical zone like the inclusive list filters', () => {
    expect(isCriticalZone({ cvss: 7, epss: 0.1 })).toBe(true)
    expect(isCriticalZone({ cvss: 6.9, epss: 0.5 })).toBe(false)
  })
})
