import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'

import { FixFirstList } from '../components/dashboard/FixFirstList'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, options?: { count?: number }) =>
      options?.count === undefined ? key : `${key}:${options.count}`,
    i18n: { language: 'en', changeLanguage: vi.fn() },
  }),
}))

function renderList(belowThreshold: number, riskAccepted: number) {
  return render(
    <MemoryRouter>
      <FixFirstList
        data={[]}
        excluded={{ below_threshold: belowThreshold, risk_accepted: riskAccepted }}
      />
    </MemoryRouter>,
  )
}

describe('FixFirstList', () => {
  it('explains an empty list instead of hiding the card', () => {
    renderList(1, 0)
    expect(screen.getByText('dashboard.fixFirst')).toBeInTheDocument()
    expect(screen.getByText('dashboard.fixFirstEmpty')).toBeInTheDocument()
    expect(screen.getByText('dashboard.fixFirstExcludedBelowThreshold:1')).toBeInTheDocument()
    expect(screen.queryByText(/dashboard.fixFirstExcludedRiskAccepted/)).not.toBeInTheDocument()
  })

  it('names risk-accepted exclusions', () => {
    renderList(0, 2)
    expect(screen.getByText('dashboard.fixFirstExcludedRiskAccepted:2')).toBeInTheDocument()
    expect(screen.queryByText(/dashboard.fixFirstExcludedBelowThreshold/)).not.toBeInTheDocument()
  })
})
