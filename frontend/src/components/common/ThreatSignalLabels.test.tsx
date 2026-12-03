import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { ThreatSignalLabels } from './ThreatSignalLabels'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}))

describe('ThreatSignalLabels', () => {
  it('renders nothing in lists unless a signal is flagged', () => {
    const { container } = render(<ThreatSignalLabels isKev={false} knownRansomwareCampaign={null} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('renders only flagged signals in lists', () => {
    render(<ThreatSignalLabels isKev={true} knownRansomwareCampaign={false} />)
    expect(screen.getByText('threatSignals.kev.short')).toBeInTheDocument()
    expect(screen.queryByText('threatSignals.ransomware.short')).toBeNull()
  })

  it('states flagged, not flagged and unknown separately in detail views', () => {
    render(<ThreatSignalLabels isKev={false} knownRansomwareCampaign={undefined} showStatus />)
    expect(screen.getByText('threatSignals.kev.status.notFlagged')).toBeInTheDocument()
    // Missing data is "unknown", never rendered as "not flagged".
    expect(screen.getByText('threatSignals.ransomware.status.unknown')).toBeInTheDocument()
  })

  it('names the group for assistive technology', () => {
    render(<ThreatSignalLabels isKev={true} knownRansomwareCampaign={true} showStatus />)
    expect(screen.getByRole('group', { name: 'threatSignals.label' })).toBeInTheDocument()
    expect(screen.getByText('threatSignals.kev.status.flagged')).toBeInTheDocument()
    expect(screen.getByText('threatSignals.ransomware.status.flagged')).toBeInTheDocument()
  })
})
