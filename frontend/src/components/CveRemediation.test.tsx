import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { CveRemediationSection, RemediationCard } from './CveRemediation'
import { RemediationStatus } from '../types'
import type { RemediationItem } from '../types'

// --- Mocks ---

const mockPatch = vi.fn()
const mockGet = vi.fn()
const mockPost = vi.fn()
vi.mock('../api/client', () => ({
  api: {
    patch: (...args: unknown[]) => mockPatch(...args),
    get: (...args: unknown[]) => mockGet(...args),
    post: (...args: unknown[]) => mockPost(...args),
    delete: vi.fn(),
  },
}))

// Small cap keeps the over-the-cap test fast; the real value is 200.
vi.mock('../api/remediations', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../api/remediations')>()),
  MAX_REMEDIATION_TARGETS: 2,
}))

vi.mock('../hooks/useAuth', () => ({
  useAuth: () => ({ isSecTeam: false }),
}))

vi.mock('../hooks/useScope', () => ({
  useScope: () => ({ scopeParams: {} }),
}))

vi.mock('../api/auth', () => ({
  useUserSearch: () => ({
    isLoading: false,
    data: [{ id: 'teammate-1', username: 'teammate', full_name: 'Team Mate', display_name: 'Team Mate' }],
  }),
}))

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: { count?: number; date?: string }) => (opts?.count !== undefined ? `${key}:${opts.count}` : key === 'cveDetail.dueLabel' ? `${key}:${opts?.date}` : key),
    i18n: { language: 'en', changeLanguage: vi.fn() },
  }),
}))

// --- Helpers ---

function makeItem(overrides: Partial<RemediationItem> = {}): RemediationItem {
  return {
    id: 'rem-1',
    cve_id: 'CVE-2024-0001',
    namespace: 'payments',
    cluster_name: 'cluster-a',
    status: RemediationStatus.open,
    assigned_to: null,
    assigned_to_name: null,
    created_by: 'test-user-1',
    created_by_name: 'Test User',
    resolved_by: null,
    resolved_by_name: null,
    target_date: null,
    notes: null,
    wont_fix_reason: null,
    auto_resolved: false,
    resolved_at: null,
    verified_at: null,
    created_at: '2026-09-01T00:00:00Z',
    updated_at: '2026-09-01T00:00:00Z',
    is_overdue: false,
    ...overrides,
  }
}

function renderCard(item: RemediationItem) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  const labels = { open: 'open', in_progress: 'in_progress', resolved: 'resolved', wont_fix: 'wont_fix' }
  const ui = (i: RemediationItem) => (
    <QueryClientProvider client={queryClient}>
      <RemediationCard item={i} remStatusLabels={labels} />
    </QueryClientProvider>
  )
  const result = render(ui(item))
  return { ...result, rerenderWith: (i: RemediationItem) => result.rerender(ui(i)) }
}

// --- Tests ---

describe('RemediationCard assignment', () => {
  it('shows the calendar target date without a time zone shift', () => {
    renderCard(makeItem({ target_date: '2026-12-13' }))
    expect(screen.getByText('cveDetail.dueLabel:12/13/2026')).toBeInTheDocument()
  })

  beforeEach(() => {
    mockPatch.mockReset()
    mockPatch.mockResolvedValue({})
  })

  it('keeps status actions usable after assigning, so a status change can follow', async () => {
    const { rerenderWith } = renderCard(makeItem())

    fireEvent.click(screen.getByRole('button', { name: 'cveDetail.assign' }))
    fireEvent.mouseDown(await screen.findByRole('option'))

    await waitFor(() => expect(mockPatch).toHaveBeenCalledWith('/remediations/rem-1', { assigned_to: 'teammate-1' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())

    // Refetched item: assignee changed, status unchanged.
    rerenderWith(makeItem({ assigned_to: 'teammate-1', assigned_to_name: 'Team Mate' }))

    const startButton = screen.getByRole('button', { name: 'cveDetail.start' })
    await waitFor(() => expect(startButton).toBeEnabled())
    expect(screen.getByRole('button', { name: 'cveDetail.reassign' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'cveDetail.wontFix' })).toBeEnabled()

    fireEvent.click(startButton)
    await waitFor(() => expect(mockPatch).toHaveBeenLastCalledWith('/remediations/rem-1', { status: 'in_progress' }))
  })

  it('shows a failed assignment after the modal has closed', async () => {
    mockPatch.mockRejectedValue(new Error('assign failed'))
    renderCard(makeItem())

    fireEvent.click(screen.getByRole('button', { name: 'cveDetail.assign' }))
    fireEvent.mouseDown(await screen.findByRole('option'))

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(await screen.findByText(/assign failed/)).toBeInTheDocument()
  })

  it('unassigns and keeps status actions usable', async () => {
    renderCard(makeItem({ assigned_to: 'teammate-1', assigned_to_name: 'Team Mate' }))

    fireEvent.click(screen.getByRole('button', { name: 'cveDetail.unassign' }))

    await waitFor(() => expect(mockPatch).toHaveBeenCalledWith('/remediations/rem-1', { assigned_to: null }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'cveDetail.start' })).toBeEnabled())
  })

  it('offers no unassign without an assignee', () => {
    renderCard(makeItem())

    expect(screen.queryByRole('button', { name: 'cveDetail.unassign' })).toBeNull()
  })
})

describe('RemediationCard reopening', () => {
  beforeEach(() => {
    mockPatch.mockReset()
    mockPatch.mockResolvedValue({})
  })

  it.each([
    [RemediationStatus.resolved, 'in_progress'],
    [RemediationStatus.verified, 'in_progress'],
    [RemediationStatus.wont_fix, 'open'],
  ])('offers reopen on a %s remediation and sends %s', async (status, target) => {
    renderCard(makeItem({ status }))

    fireEvent.click(screen.getByRole('button', { name: 'cveDetail.reopen' }))

    await waitFor(() => expect(mockPatch).toHaveBeenCalledWith('/remediations/rem-1', { status: target }))
  })
})

describe('RemediationCard editing', () => {
  beforeEach(() => {
    mockPatch.mockReset()
    mockPatch.mockResolvedValue({})
  })

  it.each([RemediationStatus.open, RemediationStatus.in_progress])('offers edit on %s', (status) => {
    renderCard(makeItem({ status }))

    expect(screen.getByRole('button', { name: 'common.edit' })).toBeEnabled()
  })

  it.each([RemediationStatus.resolved, RemediationStatus.verified, RemediationStatus.wont_fix])(
    'offers no edit or assignment on %s',
    (status) => {
      renderCard(makeItem({ status, assigned_to: 'teammate-1', assigned_to_name: 'Team Mate' }))

      expect(screen.queryByRole('button', { name: 'common.edit' })).toBeNull()
      expect(screen.queryByRole('button', { name: 'cveDetail.reassign' })).toBeNull()
      expect(screen.queryByRole('button', { name: 'cveDetail.unassign' })).toBeNull()
    },
  )

  it('keeps status actions usable after a save', async () => {
    renderCard(makeItem())

    fireEvent.click(screen.getByRole('button', { name: 'common.edit' }))
    fireEvent.change(await screen.findByLabelText('cveDetail.notes'), { target: { value: 'New plan' } })
    fireEvent.click(screen.getByRole('button', { name: 'common.save' }))

    await waitFor(() => expect(mockPatch).toHaveBeenCalledWith('/remediations/rem-1', { notes: 'New plan' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())

    const startButton = screen.getByRole('button', { name: 'cveDetail.start' })
    expect(startButton).toBeEnabled()
    fireEvent.click(startButton)
    await waitFor(() => expect(mockPatch).toHaveBeenLastCalledWith('/remediations/rem-1', { status: 'in_progress' }))
  })
})

describe('RemediationCard notes and won\'t-fix reason', () => {
  it('labels automatic resolutions and hides the indicator after reopening', () => {
    const { rerenderWith } = renderCard(makeItem({ status: RemediationStatus.resolved, auto_resolved: true }))

    expect(screen.getByText('cveDetail.autoResolved')).toBeInTheDocument()

    rerenderWith(makeItem({ status: RemediationStatus.in_progress }))

    expect(screen.queryByText('cveDetail.autoResolved')).toBeNull()
  })

  it('shows the note and the reason side by side, and only the note after a reopen', () => {
    const { rerenderWith } = renderCard(makeItem({
      status: RemediationStatus.wont_fix,
      notes: 'Upgrade the base image',
      wont_fix_reason: 'Component is removed next sprint',
    }))

    expect(screen.getByText('Upgrade the base image')).toBeInTheDocument()
    expect(screen.getByText('cveDetail.wontFixReasonLabel')).toBeInTheDocument()
    expect(screen.getByText('Component is removed next sprint')).toBeInTheDocument()

    rerenderWith(makeItem({ notes: 'Upgrade the base image' }))

    expect(screen.getByText('Upgrade the base image')).toBeInTheDocument()
    expect(screen.queryByText('cveDetail.wontFixReasonLabel')).toBeNull()
    expect(screen.queryByText('Component is removed next sprint')).toBeNull()
  })
})

describe('CveRemediationSection multi-namespace create', () => {
  const deployments = [
    { namespace: 'payments', cluster_name: 'cluster-a' },
    { namespace: 'payments', cluster_name: 'cluster-a' },
    { namespace: 'frontend', cluster_name: 'cluster-b' },
    { namespace: 'billing', cluster_name: 'cluster-a' },
  ]

  function renderSection(existing: RemediationItem[] = []) {
    mockGet.mockResolvedValue(existing)
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
    return render(
      <QueryClientProvider client={queryClient}>
        <CveRemediationSection cveId="CVE-2024-0001" deployments={deployments} />
      </QueryClientProvider>,
    )
  }

  beforeEach(() => {
    mockGet.mockReset()
    mockPost.mockReset()
    mockPost.mockResolvedValue([])
  })

  it('creates remediations for every checked namespace in one batch request', async () => {
    renderSection()

    fireEvent.click(await screen.findByRole('button', { name: 'cveDetail.startRemediationBtn' }))
    const submit = screen.getByRole('button', { name: 'cveDetail.createRemediationsBtn:0' })
    expect(submit).toBeDisabled()

    fireEvent.click(screen.getByLabelText('cluster-a/payments · ownership.namespace'))
    fireEvent.click(screen.getByLabelText('cluster-b/frontend · ownership.namespace'))
    fireEvent.click(screen.getByRole('button', { name: 'cveDetail.createRemediationsBtn:2' }))

    await waitFor(() => expect(mockPost).toHaveBeenCalledWith('/remediations/batch', {
      cve_id: 'CVE-2024-0001',
      targets: [
        { namespace: 'payments', cluster_name: 'cluster-a', responsibility_key: 'namespace' },
        { namespace: 'frontend', cluster_name: 'cluster-b', responsibility_key: 'namespace' },
      ],
      target_date: null,
      notes: null,
      assigned_to: null,
    }))
  })

  it('keeps the assignee trigger mounted and focused after selecting a user', async () => {
    renderSection()

    fireEvent.click(await screen.findByRole('button', { name: 'cveDetail.startRemediationBtn' }))
    const trigger = screen.getByRole('button', { name: 'riskAcceptance.selectUser' })
    trigger.focus()
    fireEvent.click(trigger)
    fireEvent.mouseDown(await screen.findByRole('option'))

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(screen.getByText('@teammate')).toBeInTheDocument()
    await waitFor(() => expect(document.activeElement).toBe(trigger))
  })

  it('select all covers only namespaces without an existing remediation', async () => {
    renderSection([makeItem({ namespace: 'billing', cluster_name: 'cluster-a' })])

    fireEvent.click(await screen.findByRole('button', { name: 'cveDetail.startRemediationBtn' }))
    expect(screen.queryByLabelText(/cluster-a\/billing/)).toBeNull()

    fireEvent.click(screen.getByLabelText('cveDetail.selectAllNamespaces:2'))
    fireEvent.click(screen.getByRole('button', { name: 'cveDetail.createRemediationsBtn:2' }))

    await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(1))
    expect(mockPost.mock.calls[0][1].targets).toEqual([
      { namespace: 'payments', cluster_name: 'cluster-a', responsibility_key: 'namespace' },
      { namespace: 'frontend', cluster_name: 'cluster-b', responsibility_key: 'namespace' },
    ])
  })

  it('blocks submit above the batch cap', async () => {
    mockGet.mockResolvedValue([])
    const many = Array.from({ length: 3 }, (_, i) => ({ namespace: `ns-${i}`, cluster_name: 'cluster-a' }))
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queryClient}>
        <CveRemediationSection cveId="CVE-2024-0001" deployments={many} />
      </QueryClientProvider>,
    )

    fireEvent.click(await screen.findByRole('button', { name: 'cveDetail.startRemediationBtn' }))
    fireEvent.click(screen.getByLabelText('cveDetail.selectAllNamespaces:3'))

    expect(screen.getByText('cveDetail.tooManyNamespaces')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'cveDetail.createRemediationsBtn:3' })).toBeDisabled()
  })
})

describe('remediation escalation deadlines', () => {
  it('warns only for the selected namespace and allows a later target date', async () => {
    mockGet.mockResolvedValue([])
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const pair = { cluster_name: 'eu', namespace: 'team' }
    render(<QueryClientProvider client={queryClient}>
      <CveRemediationSection cveId="CVE-1" deployments={[pair, { cluster_name: 'pu', namespace: 'team' }]} escalationLocations={[
        { ...pair, level: 1, triggered_at: null, next_level: 2, next_level_at: '2099-01-10T00:00:00', stopped_reason: null },
        { cluster_name: 'pu', namespace: 'team', level: 1, triggered_at: null, next_level: 2, next_level_at: '2099-01-20T00:00:00', stopped_reason: null },
      ]} />
    </QueryClientProvider>)
    fireEvent.click(await screen.findByRole('button', { name: 'cveDetail.startRemediationBtn' }))
    fireEvent.change(screen.getByLabelText('cveDetail.targetDate'), { target: { value: '2099-01-15' } })
    expect(screen.queryByText('escalationStatus.remediationDeadline')).not.toBeInTheDocument()
    fireEvent.click(screen.getByLabelText(/pu\/team/))
    expect(screen.getByText('escalationStatus.remediationDeadline')).toBeInTheDocument()
    expect(screen.queryByText('escalationStatus.targetAfterDeadline')).not.toBeInTheDocument()
    fireEvent.click(screen.getByLabelText(/eu\/team/))
    expect(screen.getByText('escalationStatus.targetAfterDeadline')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'cveDetail.createRemediationsBtn:2' })).toBeEnabled()
  })
})
