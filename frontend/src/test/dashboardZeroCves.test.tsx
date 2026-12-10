/**
 * With zero visible CVEs (all fixed, below thresholds, or suppressed) the
 * dashboard must still render its stats and history panels, plus an info hint.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { Dashboard } from '../pages/Dashboard'
import { Severity } from '../types'
import type { DashboardData } from '../types'

const mockUseDashboard = vi.fn()

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { language: 'en', changeLanguage: vi.fn() },
  }),
}))

vi.mock('../api/dashboard', () => ({
  useDashboard: (...args: unknown[]) => mockUseDashboard(...args),
}))

vi.mock('../api/settings', () => ({
  useThresholds: () => ({ data: undefined }),
}))

vi.mock('../hooks/useAuth', () => ({
  useAuth: () => ({ isSecTeam: false }),
}))

// Chart libraries do not render in jsdom.
vi.mock('../components/charts/SeverityDonut', () => ({ SeverityDonut: () => <div>severity-donut</div> }))
vi.mock('../components/charts/TrendLine', () => ({ TrendLine: () => <div>history-chart</div> }))
vi.mock('../components/charts/NewCvesBarChart', () => ({ NewCvesBarChart: () => null }))
vi.mock('../components/charts/EpssRiskMatrix', () => ({ EpssRiskMatrix: () => null }))
vi.mock('../components/dashboard/NamespaceBreakdown', () => ({ NamespaceBreakdown: () => null }))
vi.mock('../components/dashboard/FixabilityDonut', () => ({ FixabilityDonut: () => null }))

function makeDashboard(totalCves: number): DashboardData {
  return {
    stat_total_cves: totalCves,
    stat_escalations: 1,
    stat_upcoming_escalations: 0,
    stat_fixable_critical_cves: 0,
    stat_open_risk_acceptances: 0,
    stat_fix_overdue_cves: 0,
    stat_in_remediation: 0,
    stat_kev_cves: 0,
    stat_ransomware_cves: 0,
    fix_overdue_threshold_days: 30,
    severity_distribution: totalCves > 0 ? [{ severity: Severity.CRITICAL, count: totalCves }] : [],
    cves_per_namespace: [],
    priority_cves: [],
    high_epss_cves: [],
    cve_trend: [{ date: '2026-11-09', critical: 0, important: 0, moderate: 0, low: 0 }],
    epss_matrix: [],
    cluster_heatmap: [],
    aging_distribution: [],
    risk_acceptance_pipeline: { requested: 0, approved: 0, rejected: 0, expired: 0 },
    fixability_breakdown: { fixable: 0, unfixable: 0 },
    cve_history: [
      { date: '2026-12-08', critical: 2, important: 0, moderate: 0, low: 0, total: 2 },
      { date: '2026-12-09', critical: 0, important: 0, moderate: 0, low: 0, total: 0 },
    ],
    mttr_by_severity: [],
    fix_first_cves: [],
    fix_first_excluded: { risk_accepted: 0, below_threshold: 0 },
  } as unknown as DashboardData
}

function renderDashboard() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <Dashboard />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('dashboard with zero visible CVEs', () => {
  it('keeps stats and history panels and shows an info hint', () => {
    mockUseDashboard.mockReturnValue({ data: makeDashboard(0), isLoading: false, error: null })
    renderDashboard()

    expect(screen.getByText('dashboard.noVisibleCves')).toBeInTheDocument()
    expect(screen.getByText('dashboard.totalCves')).toBeInTheDocument()
    expect(screen.getByText('dashboard.escalations')).toBeInTheDocument()
    expect(screen.getByText('dashboard.cveHistory')).toBeInTheDocument()
    expect(screen.getByText('history-chart')).toBeInTheDocument()
    expect(screen.getByText('dashboard.trend')).toBeInTheDocument()
    expect(screen.queryByText('dashboard.severityDistribution')).not.toBeInTheDocument()
    expect(screen.queryByText('severity-donut')).not.toBeInTheDocument()
  })

  it('shows no hint and the severity donut when CVEs are visible', () => {
    mockUseDashboard.mockReturnValue({ data: makeDashboard(3), isLoading: false, error: null })
    renderDashboard()

    expect(screen.queryByText('dashboard.noVisibleCves')).not.toBeInTheDocument()
    expect(screen.getByText('dashboard.severityDistribution')).toBeInTheDocument()
    expect(screen.getByText('severity-donut')).toBeInTheDocument()
  })
})
