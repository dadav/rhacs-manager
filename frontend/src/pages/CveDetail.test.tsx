import { describe, it, expect, vi, beforeEach } from 'vitest'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router'
import { CveDetail } from './CveDetail'
import { RiskAcceptanceDetail } from './RiskAcceptanceDetail'
import { ToastProvider } from '../components/ToastContext'
import type { CveDetail as CveDetailType } from '../types'
import { RiskStatus, Severity } from '../types'

// --- Mocks ---

const mockUseCveDetail = vi.fn()
const mockUseCveComments = vi.fn()
const mockUseAddCveComment = vi.fn()
const mockUseEditCveComment = vi.fn()
const mockUseDeleteCveComment = vi.fn()
vi.mock('../api/cves', () => ({
  useCveDetail: (...args: unknown[]) => mockUseCveDetail(...args),
  useCveComments: (...args: unknown[]) => mockUseCveComments(...args),
  useAddCveComment: (...args: unknown[]) => mockUseAddCveComment(...args),
  useEditCveComment: (...args: unknown[]) => mockUseEditCveComment(...args),
  useDeleteCveComment: (...args: unknown[]) => mockUseDeleteCveComment(...args),
}))

vi.mock('../api/suppressionRules', () => ({
  useCreateSuppressionRule: () => ({ mutateAsync: vi.fn(), isPending: false }),
}))

vi.mock('../api/subscriptions', () => ({
  useCveSubscription: () => ({ data: { cve_id: 'CVE-2024-1234', subscribed: false }, isLoading: false }),
  useSetCveSubscription: () => ({ mutate: vi.fn(), isPending: false, isError: false, error: null }),
}))

vi.mock('../api/remediations', () => ({
  useRemediationsByCve: () => ({ data: [], isLoading: false }),
}))

let mockIsSecTeam = false
vi.mock('../hooks/useAuth', () => ({
  useAuth: () => ({
    user: { id: '1', username: 'testuser', email: 'test@example.com', role: 'team_member', is_sec_team: false, onboarding_completed: true, namespaces: [] },
    isLoading: false,
    isSecTeam: mockIsSecTeam,
    isAuthenticated: true,
    namespaces: [],
    hasNamespaces: false,
  }),
}))

let mockScopeSearchString = ''
let mockScopeParams: { cluster?: string; namespace?: string } = {}
vi.mock('../hooks/useScope', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../hooks/useScope')>()),
  useScope: () => ({
    cluster: mockScopeParams.cluster,
    namespace: mockScopeParams.namespace,
    scopeParams: mockScopeParams,
    setScope: vi.fn(),
    scopeSearchString: mockScopeSearchString,
  }),
}))

vi.mock('react-i18next', () => ({
  // i18n/index.ts calls i18n.use(initReactI18next) at import time; provide a stub
  // so the mock does not drop this export when client.ts is loaded transitively.
  initReactI18next: { type: '3rdParty', init: () => {} },
  useTranslation: () => ({
    t: (key: string, opts?: Record<string, unknown>) => {
      if (opts?.count !== undefined) return `${key} (${opts.count})`
      return key
    },
    i18n: { language: 'en', changeLanguage: vi.fn() },
  }),
}))

vi.mock('../components/CveWorkflowStepper', () => ({
  CveWorkflowStepper: () => <div data-testid="workflow-stepper" />,
}))

vi.mock('../components/CveLifecycleTimeline', () => ({
  CveLifecycleTimeline: () => <div data-testid="lifecycle-timeline" />,
}))

vi.mock('../components/CveRemediation', () => ({
  CveRemediationSection: () => <div data-testid="remediation-section" />,
}))

vi.mock('../components/common/EpssBadge', () => ({
  EpssBadge: ({ value }: { value: number }) => <span>{value}</span>,
}))

vi.mock('../components/common/SeverityBadge', () => ({
  SeverityBadge: ({ severity }: { severity: number }) => <span>sev-{severity}</span>,
}))

// --- Helpers ---

function makeCveDetail(overrides: Partial<CveDetailType> = {}): CveDetailType {
  return {
    cve_id: 'CVE-2024-1234',
    severity: Severity.CRITICAL,
    cvss: 9.8,
    epss_probability: 0.92,
    impact_score: 5.9,
    fixable: true,
    fixed_by: '2.0.0',
    affected_images: 2,
    affected_deployments: 4,
    first_seen: '2024-01-15T00:00:00Z',
    published_on: '2024-01-10T00:00:00Z',
    origins: ['red_hat'],
    has_priority: false,
    priority_level: null,
    priority_deadline: null,
    component_names: ['openssl'],
    has_risk_acceptance: false,
    risk_acceptance_status: null,
    risk_acceptance_id: null,
    is_suppressed: false,
    suppression_requested: false,
    affected_deployments_list: [
      { deployment_id: 'd1', deployment_name: 'api-server', namespace: 'prod', cluster_name: 'cluster-a', image_name: 'registry/api:v1', first_seen: '2025-01-15T10:00:00Z' },
    ],
    components: [
      { component_name: 'openssl', component_version: '1.1.1', fixable: true, fixed_by: '2.0.0', origin: 'red_hat' },
    ],
    origin_ratings: [
      { origin: 'red_hat', severity: Severity.CRITICAL, cvss: 9.8, components: 1 },
    ],
    contact_emails: ['sec@example.com'],
    cvss_metric_urls: [],
    priority_reason: null,
    priority_set_by_name: null,
    priority_created_at: null,
    risk_acceptance_requested_at: null,
    risk_acceptance_reviewed_at: null,
    escalation_level1_at: null,
    escalation_level2_at: null,
    escalation_level3_at: null,
    escalation_level1_expected: null,
    escalation_level2_expected: null,
    escalation_level3_expected: null,
    no_longer_affected: false,
    ...overrides,
  }
}

function createWrapper(cveId: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return function Wrapper({ children }: { children: React.ReactNode }) {
    return (
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={[`/vulnerabilities/${cveId}`]}>
          <Routes>
            <Route path="/vulnerabilities/:cveId" element={children} />
            <Route path="/risk-acceptances/:id" element={<ToastProvider><RiskAcceptanceDetail /></ToastProvider>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    )
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  mockIsSecTeam = false
  mockScopeSearchString = ''
  mockScopeParams = {}
  mockUseCveComments.mockReturnValue({ data: [], isLoading: false })
  mockUseAddCveComment.mockReturnValue({ mutateAsync: vi.fn(), isPending: false })
  mockUseEditCveComment.mockReturnValue({ mutateAsync: vi.fn(), isPending: false })
  mockUseDeleteCveComment.mockReturnValue({ mutateAsync: vi.fn(), isPending: false })
})

// --- Tests ---

describe('CveDetail', () => {
  it.each([RiskStatus.approved, RiskStatus.requested] as const)('allows another request when a different user has status %s', status => {
    const deployment = makeCveDetail().affected_deployments_list[0]
    const cve = makeCveDetail({
      has_risk_acceptance: true,
      risk_acceptance_status: status,
      risk_acceptance_id: 'other',
      active_risk_acceptances: [{
        id: 'other', status, created_by: '2', created_by_name: 'Alex',
        scope: { mode: 'deployment', targets: [{ cluster_name: 'cluster-a', namespace: 'prod', deployment_id: 'd1' }] },
      }],
      affected_deployments_list: [
        { ...deployment, risk_acceptance_status: status },
        { ...deployment, deployment_id: 'd2', deployment_name: 'worker' },
      ],
    })
    mockUseCveDetail.mockReturnValue({ data: cve, isLoading: false, error: null })
    render(<CveDetail />, { wrapper: createWrapper(cve.cve_id) })

    expect(screen.queryByText('cveDetail.riskAccepted')).not.toBeInTheDocument()
    expect(screen.queryByText('cveDetail.editRiskAcceptance')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'cveDetail.requestRiskAcceptance' }))
    expect(screen.getByRole('radio', { name: 'riskAcceptance.scopeDeployment' })).toBeChecked()
    expect(screen.getByRole('checkbox', { name: /api-server/ })).not.toBeChecked()
    expect(screen.getByRole('checkbox', { name: /worker/ })).not.toBeChecked()
    fireEvent.click(screen.getByRole('radio', { name: 'riskAcceptance.scopeNamespace' }))
    expect(screen.getByRole('radio', { name: 'riskAcceptance.scopeNamespace' })).toBeChecked()
  })

  it('only offers edits for own approved acceptances and hides creation for security', () => {
    const scope = { mode: 'namespace' as const, targets: [{ cluster_name: 'cluster-a', namespace: 'prod' }] }
    const cve = makeCveDetail({
      has_risk_acceptance: true,
      risk_acceptance_status: RiskStatus.approved,
      risk_acceptance_id: 'other',
      active_risk_acceptances: [
        { id: 'other', status: RiskStatus.approved, created_by: '2', created_by_name: 'Alex', scope },
        { id: 'own', status: RiskStatus.approved, created_by: '1', created_by_name: 'Sam', scope: { mode: 'deployment', targets: [{ ...scope.targets[0], deployment_id: 'd1' }] } },
        { id: 'pending', status: RiskStatus.requested, created_by: '1', created_by_name: 'Sam', scope: { mode: 'all', targets: [] } },
      ],
    })
    mockUseCveDetail.mockReturnValue({ data: cve, isLoading: false, error: null })
    const { rerender } = render(<CveDetail />, { wrapper: createWrapper(cve.cve_id) })
    expect(screen.getAllByText('cveDetail.viewRiskAcceptance')).toHaveLength(3)
    expect(screen.getByRole('link', { name: 'cveDetail.editRiskAcceptance' })).toHaveAttribute('href', '/risk-acceptances/own?edit=1')
    mockIsSecTeam = true
    rerender(<CveDetail />)
    expect(screen.queryByText('cveDetail.requestRiskAcceptance')).not.toBeInTheDocument()
  })

  it.each(['scope', 'CVE'] as const)('resets all list searches, pages and page sizes when the %s changes', context => {
    function NextCve() {
      const navigate = useNavigate()
      return <button onClick={() => navigate('/vulnerabilities/CVE-2024-5678')}>Next CVE</button>
    }
    const base = makeCveDetail()
    const cve = makeCveDetail({
      affected_deployments_list: Array.from({ length: 25 }, (_, index) => ({ ...base.affected_deployments_list[0], deployment_id: `d${index}`, deployment_name: `app-${index}` })),
      component_placements: Array.from({ length: 25 }, (_, index) => ({
        image_id: `image-${index}`, image_name: `registry/image-${index}`, component_name: `package-${index}`,
        component_version: '1', fixed_by: '2', fixable: true, source: 'java', location: null, embedded_in: null, cves_at_location: null,
      })),
      escalation_locations: Array.from({ length: 25 }, (_, index) => ({
        cluster_name: `cluster-${index}`, namespace: 'team', level: 1, triggered_at: null, next_level: null, next_level_at: null, stopped_reason: null,
      })),
    })
    mockUseCveDetail.mockReturnValue({ data: cve, isLoading: false, error: null })
    const view = <><CveDetail /><NextCve /></>
    const { rerender } = render(view, { wrapper: createWrapper(cve.cve_id) })

    function alterListState() {
      const searches = screen.getAllByRole('textbox', { name: 'listControls.search' })
      for (const [index, input] of searches.entries()) {
        fireEvent.change(input, { target: { value: ['cluster', 'app'][index] } })
        const card = input.closest<HTMLElement>('.pf-v6-c-card')!
        fireEvent.click(within(card).getAllByRole('button', { name: 'listControls.pagination.options' })[0])
        fireEvent.click(screen.getByRole('menuitem', { name: '10 listControls.pagination.perPage' }))
        fireEvent.click(within(card).getAllByRole('button', { name: 'listControls.pagination.next' })[0])
      }
    }
    function expectReset() {
      for (const input of screen.getAllByRole('textbox', { name: 'listControls.search' })) {
        expect(input).toHaveValue('')
        const card = input.closest<HTMLElement>('.pf-v6-c-card')!
        expect(within(card).getAllByRole('row')).toHaveLength(21)
        expect(within(card).getAllByRole('button', { name: 'listControls.pagination.previous' })[0]).toBeDisabled()
      }
    }

    alterListState()
    if (context === 'scope') {
      mockScopeSearchString = 'cluster=cluster-a&ns=prod'
      rerender(<><CveDetail /><NextCve /></>)
    } else {
      mockUseCveDetail.mockReturnValue({ data: { ...cve, cve_id: 'CVE-2024-5678' }, isLoading: false, error: null })
      fireEvent.click(screen.getByRole('button', { name: 'Next CVE' }))
    }
    expectReset()
  }, 15000)

  it('requests the detail with the sidebar scope', () => {
    mockScopeParams = { cluster: 'cluster-a', namespace: 'payments' }
    mockUseCveDetail.mockReturnValue({ data: undefined, isLoading: true, error: null })

    render(<CveDetail />, { wrapper: createWrapper('CVE-2024-1234') })

    expect(mockUseCveDetail).toHaveBeenCalledWith('CVE-2024-1234', { cluster: 'cluster-a', namespace: 'payments' })
  })

  it('renders loading state', () => {
    mockUseCveDetail.mockReturnValue({ data: undefined, isLoading: true, error: null })

    const { container } = render(<CveDetail />, { wrapper: createWrapper('CVE-2024-1234') })
    // Loading state renders Skeleton components
    const skeletons = container.querySelectorAll('.pf-v6-c-skeleton')
    expect(skeletons.length).toBeGreaterThan(0)
  })

  it('renders CVE detail fields', () => {
    const cve = makeCveDetail()
    mockUseCveDetail.mockReturnValue({ data: cve, isLoading: false, error: null })

    render(<CveDetail />, { wrapper: createWrapper('CVE-2024-1234') })

    // CVE ID is displayed (appears in breadcrumb and title)
    expect(screen.getAllByText('CVE-2024-1234').length).toBeGreaterThanOrEqual(1)
    // CVSS value is shown
    expect(screen.getByText('9.8')).toBeInTheDocument()
    expect(screen.queryByText('fixGuidance.title')).not.toBeInTheDocument()
    // Contact email
    expect(screen.getByText('sec@example.com')).toBeInTheDocument()
    // Deployment name
    expect(screen.getByText('api-server')).toBeInTheDocument()
    // Affected image count (no longer a CVE list column, so it must be shown here)
    const imagesRow = screen.getByText('cves.affectedImages').closest('tr')
    expect(imagesRow).not.toBeNull()
    expect(within(imagesRow!).getByText('2')).toBeInTheDocument()
  })

  it('keeps scope and the threshold opt-out on return and deployment links', () => {
    mockScopeSearchString = 'ns=prod&ignore_thresholds=1'
    const cve = makeCveDetail()
    mockUseCveDetail.mockReturnValue({ data: cve, isLoading: false, error: null })

    render(<CveDetail />, { wrapper: createWrapper('CVE-2024-1234') })

    expect(screen.getByRole('link', { name: 'nav.cves' })).toHaveAttribute('href', '/vulnerabilities?ns=prod&ignore_thresholds=1')
    const fixesHref = screen.getByTitle('cveDetail.deploymentFixesLink').getAttribute('href') ?? ''
    const fixesParams = new URLSearchParams(fixesHref.split('?')[1])
    expect(fixesParams.get('deployment_id')).toBe('d1')
    // Pinned to the deployment's own namespace, opt-out carried over.
    expect(fixesParams.get('cluster')).toBe('cluster-a')
    expect(fixesParams.get('ns')).toBe('prod')
    expect(fixesParams.get('ignore_thresholds')).toBe('1')
  })

  it('shows the subscribe toggle in the header', () => {
    mockUseCveDetail.mockReturnValue({ data: makeCveDetail(), isLoading: false, error: null })

    render(<CveDetail />, { wrapper: createWrapper('CVE-2024-1234') })

    expect(screen.getByRole('button', { name: /subscription.subscribe/ })).toBeInTheDocument()
  })

  it('offers the request actions while the CVE affects the user', () => {
    mockUseCveDetail.mockReturnValue({ data: makeCveDetail(), isLoading: false, error: null })

    render(<CveDetail />, { wrapper: createWrapper('CVE-2024-1234') })

    expect(screen.queryByText('cveDetail.noLongerAffectedTitle')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'cveDetail.requestRiskAcceptance' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'cveDetail.requestFalsePositive' })).toBeInTheDocument()
    expect(screen.queryByTestId('action-guidance')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'cveDetail.actionGuideTitle' }))
    expect(screen.getByTestId('action-guidance')).toHaveTextContent('cveDetail.actionGuideFalsePositive')
  })

  it('shows a banner and hides request actions when the CVE no longer affects the user', () => {
    const cve = makeCveDetail({
      no_longer_affected: true,
      affected_deployments: 0,
      affected_deployments_list: [],
      components: [],
    component_placements: [],
    escalation_locations: [],
      contact_emails: [],
    })
    mockUseCveDetail.mockReturnValue({ data: cve, isLoading: false, error: null })

    render(<CveDetail />, { wrapper: createWrapper('CVE-2024-1234') })

    expect(screen.getByText('cveDetail.noLongerAffectedTitle')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'cveDetail.requestRiskAcceptance' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'cveDetail.requestFalsePositive' })).not.toBeInTheDocument()
    expect(screen.queryByTestId('action-guidance')).not.toBeInTheDocument()
    // Subscribing requires an affected deployment; the user is not subscribed, so no toggle.
    expect(screen.queryByRole('button', { name: /subscription.subscribe/ })).not.toBeInTheDocument()
    // Comments stay available.
    expect(screen.getByText('cveDetail.noComments')).toBeInTheDocument()
  })

  it('shows error state when CVE not found', () => {
    mockUseCveDetail.mockReturnValue({ data: undefined, isLoading: false, error: new Error('Not found') })

    render(<CveDetail />, { wrapper: createWrapper('CVE-9999-0000') })
    expect(screen.getByText(/Not found/)).toBeInTheDocument()
  })

  it.each([
    ['the scope message', 'This CVE was not found in the selected scope.'],
    ['other API errors', 'Internal Server Error'],
  ])('replaces the open detail with %s after a scope change', (_label, message) => {
    mockUseCveDetail.mockReturnValue({ data: makeCveDetail(), isLoading: false, error: null })
    const { rerender } = render(<CveDetail />, { wrapper: createWrapper('CVE-2024-1234') })
    expect(screen.getByText('api-server')).toBeInTheDocument()

    mockScopeParams = { cluster: 'cluster-b', namespace: 'other' }
    mockUseCveDetail.mockReturnValue({ data: undefined, isLoading: false, error: new Error(message) })
    rerender(<CveDetail />)

    expect(mockUseCveDetail).toHaveBeenLastCalledWith('CVE-2024-1234', { cluster: 'cluster-b', namespace: 'other' })
    expect(screen.getByText(`common.error: ${message}`)).toBeInTheDocument()
    expect(screen.queryByText('api-server')).not.toBeInTheDocument()
    expect(screen.queryByText('sec@example.com')).not.toBeInTheDocument()
  })

  it('renders nothing when data is undefined and no error', () => {
    mockUseCveDetail.mockReturnValue({ data: undefined, isLoading: false, error: null })

    const { container } = render(<CveDetail />, { wrapper: createWrapper('CVE-2024-1234') })
    // Component returns null when !isLoading && !error && !cve
    expect(container.innerHTML).toBe('')
  })

  it('shows data sources and hides the per-source card for a single source', () => {
    mockUseCveDetail.mockReturnValue({ data: makeCveDetail(), isLoading: false, error: null })

    render(<CveDetail />, { wrapper: createWrapper('CVE-2024-1234') })

    const sourcesRow = screen.getByText('cveDetail.origins').closest('tr')
    expect(within(sourcesRow!).getByText('cves.origin.red_hat')).toBeInTheDocument()
    expect(screen.queryByText('cveDetail.originRatingsTitle')).not.toBeInTheDocument()
  })

  it('shows the per-source rating card when sources disagree', () => {
    const cve = makeCveDetail({
      origins: ['debian', 'red_hat'],
      origin_ratings: [
        { origin: 'debian', severity: Severity.CRITICAL, cvss: 9.8, components: 1 },
        { origin: 'red_hat', severity: Severity.MODERATE, cvss: 5.5, components: 2 },
        { origin: null, severity: Severity.IMPORTANT, cvss: 7.0, components: 1 },
        { origin: 'ubuntu', severity: Severity.MODERATE, cvss: 0, components: 1 },
      ],
    })
    mockUseCveDetail.mockReturnValue({ data: cve, isLoading: false, error: null })

    render(<CveDetail />, { wrapper: createWrapper('CVE-2024-1234') })

    const table = screen.getByRole('grid', { name: 'cveDetail.originRatingsTitle' })
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows).toHaveLength(4)
    expect(within(rows[0]).getByText('cves.origin.debian')).toBeInTheDocument()
    expect(within(rows[0]).getByText(`sev-${Severity.CRITICAL}`)).toBeInTheDocument()
    expect(within(rows[1]).getByText('cves.origin.red_hat')).toBeInTheDocument()
    expect(within(rows[1]).getByText(`sev-${Severity.MODERATE}`)).toBeInTheDocument()
    expect(within(rows[2]).getByText('cves.origin.unknown')).toBeInTheDocument()
    // A feed without a CVSS score shows a dash, not 0.0.
    expect(within(rows[3]).getByText('–')).toBeInTheDocument()
  })

  it('marks the data source unknown for CVEs scanned before ACS 4.11.6', () => {
    const cve = makeCveDetail({
      origins: [],
      origin_ratings: [],
      components: [{ component_name: 'openssl', component_version: '1.1.1', fixable: true, fixed_by: '2.0.0', origin: null }],
    })
    mockUseCveDetail.mockReturnValue({ data: cve, isLoading: false, error: null })

    render(<CveDetail />, { wrapper: createWrapper('CVE-2024-1234') })

    expect(screen.getByText('cveDetail.originsUnknown')).toBeInTheDocument()
  })
})


it('shows aliases to readers and exposes editing only to the security team', () => {
  mockUseCveDetail.mockReturnValue({ data: makeCveDetail({ aliases: ['Heartbleed'] }), isLoading: false })
  const { rerender } = render(<CveDetail />, { wrapper: createWrapper('CVE-2024-1234') })
  expect(screen.getAllByText('Heartbleed').length).toBeGreaterThan(0)
  expect(screen.queryByRole('button', { name: 'cveAliases.edit' })).not.toBeInTheDocument()
  mockIsSecTeam = true
  rerender(<CveDetail />)
  expect(screen.getByRole('button', { name: 'cveAliases.edit' })).toBeInTheDocument()
})
