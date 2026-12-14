import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, useNavigate } from 'react-router'
import i18n from '../i18n'
import { Severity, type AffectedDeployment, type ImpactAnalysisPreview, type ImpactAnalysisResult } from '../types'
import { ApiRequestError } from '../api/client'
import { ImpactAnalysisModal } from './ImpactAnalysisModal'
import { CveAffectedDeployments } from './CveAffectedDeployments'

const DEPLOYMENT: AffectedDeployment = {
  deployment_id: '11111111-1111-1111-1111-111111111111', deployment_name: 'payments-api', namespace: 'payments',
  cluster_name: 'cluster-a', image_id: 'img-1', image_name: 'registry.example/payments:1.0', first_seen: '2026-01-01T12:00:00Z',
}

const PREVIEW: ImpactAnalysisPreview = {
  cve_id: 'CVE-2024-0001', deployment_id: DEPLOYMENT.deployment_id, deployment_name: 'payments-api',
  namespace: 'payments', cluster_name: 'cluster-a', severity: Severity.IMPORTANT, cvss: 7.5, epss_probability: 0.42,
  is_kev: true,
  images: [{ label: 'image-1', image_id: 'img-1', image_name: 'registry.example/payments:1.0' }],
  findings: [{ image_label: 'image-1', component_name: 'openssl', component_version: '3.0.1', fixable: true, fixed_by: '3.0.2' }],
  transmitted: { cve_id: 'CVE-2024-0001', images: [{ label: 'image-1', components: [{ name: 'openssl' }] }] },
  context_chars: 120, max_context_chars: 24000,
}

function result(summary: string): ImpactAnalysisResult {
  return {
    ...PREVIEW,
    analysis: {
      summary, impacts: ['Remote attacker could read memory'], prerequisites: ['TLS endpoint exposed'],
      recommendations: ['Update openssl to 3.0.2'], open_questions: [],
    },
    duration_ms: 1500,
  }
}

const previewState = vi.hoisted(() => ({ current: {} as Record<string, unknown> }))
const runMock = vi.hoisted(() => vi.fn())

vi.mock('../api/impactAnalysis', () => ({
  useImpactAnalysisPreview: () => previewState.current,
  runImpactAnalysis: runMock,
}))

function previewSuccess() {
  previewState.current = { status: 'success', isPending: false, isError: false, isSuccess: true, data: PREVIEW, error: null }
}

interface Deferred { resolve: (value: ImpactAnalysisResult) => void; reject: (error: unknown) => void; signal: AbortSignal }

/** Each runImpactAnalysis call returns a promise the test settles explicitly. */
function deferRuns(): Deferred[] {
  const calls: Deferred[] = []
  runMock.mockImplementation((_cve: string, _dep: string, _scope: unknown, signal: AbortSignal) =>
    new Promise<ImpactAnalysisResult>((resolve, reject) => { calls.push({ resolve, reject, signal }) }))
  return calls
}

function renderModal(onClose = vi.fn()) {
  render(<ImpactAnalysisModal cveId="CVE-2024-0001" deployment={DEPLOYMENT} scope={{ cluster: 'cluster-a' }} onClose={onClose} />)
  return onClose
}

function button(name: string) { return screen.getByRole('button', { name }) }

beforeEach(async () => {
  await i18n.changeLanguage('en')
  runMock.mockReset()
  previewSuccess()
})

afterEach(() => { vi.restoreAllMocks() })

describe('ImpactAnalysisModal', () => {
  it('shows context, facts and the transmitted data but sends nothing before confirmation', () => {
    renderModal()
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByText('payments-api')).toBeInTheDocument()
    expect(within(dialog).getByText('cluster-a')).toBeInTheDocument()
    expect(within(dialog).getByText('payments')).toBeInTheDocument()
    expect(within(dialog).getByText('openssl')).toBeInTheDocument()
    expect(within(dialog).getByText('3.0.2')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Show transmitted data' }))
    expect(screen.getByRole('region', { name: 'Data transmitted to the model (JSON)' }).textContent).toContain('"cve_id": "CVE-2024-0001"')
    expect(screen.getByRole('status')).toHaveTextContent('Preview ready')
    expect(screen.getByLabelText('AI analysis: waiting for your confirmation')).toBeInTheDocument()
    expect(runMock).not.toHaveBeenCalled()
  })

  it('keeps the send button disabled while the findings load', () => {
    previewState.current = { status: 'pending', isPending: true, isError: false, isSuccess: false, data: undefined, error: null }
    renderModal()
    expect(button('Send data and analyze')).toBeDisabled()
    expect(screen.getByLabelText('Determine images and components: running')).toBeInTheDocument()
  })

  it('shows a localized preview error without offering the analysis', () => {
    previewState.current = { status: 'error', isPending: false, isError: true, isSuccess: false, data: undefined, error: new ApiRequestError(404, 'Not affected anymore') }
    renderModal()
    expect(screen.getByText('Not affected anymore')).toBeInTheDocument()
    expect(button('Send data and analyze')).toBeDisabled()
  })

  it('renders a successful analysis as plain text, separate from the facts, and focuses the result', async () => {
    const runs = deferRuns()
    renderModal()
    fireEvent.click(button('Send data and analyze'))
    expect(runMock).toHaveBeenCalledWith('CVE-2024-0001', DEPLOYMENT.deployment_id, { cluster: 'cluster-a' }, expect.any(AbortSignal))
    expect(screen.getByRole('status')).toHaveTextContent('The model is analyzing')
    await act(async () => { runs[0].resolve(result('<img src=x onerror="alert(1)">Summary text')) })
    expect(screen.getByText('<img src=x onerror="alert(1)">Summary text')).toBeInTheDocument()
    expect(document.querySelector('img')).toBeNull()
    expect(screen.getByText('Update openssl to 3.0.2')).toBeInTheDocument()
    expect(screen.getByText('AI-generated assessment')).toBeInTheDocument()
    expect(screen.getByText('RHACS findings (evidence)')).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('heading', { name: 'AI assessment' })).toHaveFocus())
    expect(button('Analyze again')).toBeEnabled()
    expect(button('Copy result')).toBeEnabled()
  })

  it('shows the backend error and allows an explicit retry', async () => {
    const runs = deferRuns()
    renderModal()
    fireEvent.click(button('Send data and analyze'))
    await act(async () => { runs[0].reject(new ApiRequestError(504, 'The model did not answer in time')) })
    expect(screen.getByText('The model did not answer in time')).toBeInTheDocument()
    fireEvent.click(button('Analyze again'))
    expect(runMock).toHaveBeenCalledTimes(2)
    await act(async () => { runs[1].resolve(result('Second try')) })
    expect(screen.getByText('Second try')).toBeInTheDocument()
  })

  it('aborts on cancel and discards a late result', async () => {
    const runs = deferRuns()
    renderModal()
    fireEvent.click(button('Send data and analyze'))
    fireEvent.click(button('Cancel analysis'))
    expect(runs[0].signal.aborted).toBe(true)
    expect(screen.getByText(/The analysis was cancelled\. A result that arrives later is discarded/)).toBeInTheDocument()
    await act(async () => { runs[0].resolve(result('Too late')) })
    expect(screen.queryByText('Too late')).not.toBeInTheDocument()
  })

  it('shows only the newest result when an older request settles later', async () => {
    const runs = deferRuns()
    renderModal()
    fireEvent.click(button('Send data and analyze'))
    await act(async () => { runs[0].reject(new ApiRequestError(502, 'Upstream error')) })
    fireEvent.click(button('Analyze again'))
    await act(async () => { runs[1].resolve(result('Newest')) })
    await act(async () => { runs[0].resolve(result('Stale')) })
    expect(screen.getByText('Newest')).toBeInTheDocument()
    expect(screen.queryByText('Stale')).not.toBeInTheDocument()
  })

  it('aborts the running request when the modal closes', () => {
    const runs = deferRuns()
    const onClose = renderModal()
    fireEvent.click(button('Send data and analyze'))
    // The footer button; the header X carries the same accessible name.
    fireEvent.click(screen.getAllByRole('button', { name: 'Close' }).at(-1)!)
    expect(runs[0].signal.aborted).toBe(true)
    expect(onClose).toHaveBeenCalled()
  })

  it('copies the facts and the AI text as plain text', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    const runs = deferRuns()
    renderModal()
    fireEvent.click(button('Send data and analyze'))
    await act(async () => { runs[0].resolve(result('Copied summary')) })
    await act(async () => { fireEvent.click(button('Copy result')) })
    const text = writeText.mock.calls[0][0] as string
    expect(text).toContain('CVE-2024-0001 / cluster-a / payments / payments-api')
    expect(text).toContain('openssl 3.0.1')
    expect(text).toContain('Copied summary')
    expect(screen.getByRole('status')).toHaveTextContent('Result copied to the clipboard.')
  })

  it('is localized in German', async () => {
    await i18n.changeLanguage('de')
    renderModal()
    expect(screen.getByText('CVE-Auswirkungen mit KI analysieren')).toBeInTheDocument()
    expect(button('Daten senden und analysieren')).toBeEnabled()
  })
})

describe('ImpactAnalysisModal waiting animation', () => {
  const loading = () => document.querySelector('.impact-analysis-loading')
  const loadingMessage = () => document.querySelector('.impact-analysis-loading__message')?.textContent
  const loadingElapsed = () => document.querySelector('.impact-analysis-loading__elapsed')?.textContent

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'Date'] })
  })
  afterEach(() => { vi.useRealTimers() })

  it('shows the animation only while running and switches straight to the result', async () => {
    const runs = deferRuns()
    renderModal()
    expect(loading()).toBeNull()
    fireEvent.click(button('Send data and analyze'))
    expect(loadingMessage()).toBe('How relevant is CVE-2024-0001 for payments-api?')
    act(() => { vi.advanceTimersByTime(6000) })
    expect(loadingMessage()).toBe('Which components are affected by the vulnerability?')
    await act(async () => { runs[0].resolve(result('Fast answer')) })
    expect(screen.getByText('Fast answer')).toBeInTheDocument()
    expect(loading()).toBeNull()
  })

  it('replaces the loader with a fresh warning and assessment together after every successful run', async () => {
    const runs = deferRuns()
    renderModal()
    const facts = screen.getByRole('region', { name: 'RHACS findings (evidence)' })
    const resultBlock = () => document.querySelector<HTMLElement>('.impact-analysis-result')

    for (const action of ['Send data and analyze', 'Analyze again']) {
      fireEvent.click(button(action))
      expect(resultBlock()).toBeNull()
      expect(facts.nextElementSibling).toBe(loading())
      const summary = `Answer ${runs.length}`
      await act(async () => { runs.at(-1)!.resolve(result(summary)) })

      expect(facts).toBeInTheDocument()
      expect(loading()).toBeNull()
      const block = resultBlock()!
      expect(facts.nextElementSibling).toBe(block)
      expect(within(block).getByText('AI-generated assessment')).toBeInTheDocument()
      expect(within(block).getByRole('region', { name: 'AI assessment' })).toHaveTextContent(summary)
      expect(within(block).getByRole('heading', { name: 'AI assessment' })).toHaveFocus()
    }
  })

  it('starts the sequence and the elapsed time over on retry', async () => {
    const runs = deferRuns()
    renderModal()
    fireEvent.click(button('Send data and analyze'))
    act(() => { vi.advanceTimersByTime(20000) })
    expect(loadingElapsed()).toBe('Elapsed time 00:20')
    expect(loadingMessage()).toBe('What impact could this have on payments-api?')
    await act(async () => { runs[0].reject(new ApiRequestError(504, 'The model did not answer in time')) })
    expect(loading()).toBeNull()
    fireEvent.click(button('Analyze again'))
    expect(loadingMessage()).toBe('How relevant is CVE-2024-0001 for payments-api?')
    expect(loadingElapsed()).toBe('Elapsed time 00:00')
  })

  it('removes the animation on cancel and ignores a late answer', async () => {
    const runs = deferRuns()
    renderModal()
    fireEvent.click(button('Send data and analyze'))
    act(() => { vi.advanceTimersByTime(3000) })
    fireEvent.click(button('Cancel analysis'))
    expect(loading()).toBeNull()
    await act(async () => { runs[0].resolve(result('Too late')) })
    act(() => { vi.advanceTimersByTime(60000) })
    expect(loading()).toBeNull()
    expect(screen.queryByText('Too late')).not.toBeInTheDocument()
  })
})

describe('CveAffectedDeployments AI action', () => {
  function renderList(impactAnalysisEnabled: boolean) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/?cluster=cluster-a']}>
          <CveAffectedDeployments deployments={[DEPLOYMENT]} cveId="CVE-2024-0001" impactAnalysisEnabled={impactAnalysisEnabled} />
        </MemoryRouter>
      </QueryClientProvider>,
    )
  }

  it('offers no action when the integration is disabled', () => {
    renderList(false)
    expect(screen.queryByRole('button', { name: /with AI/ })).not.toBeInTheDocument()
  })

  it('opens the confirmation modal for the selected deployment', () => {
    renderList(true)
    fireEvent.click(button('Analyze the impact on payments-api with AI'))
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    expect(runMock).not.toHaveBeenCalled()
  })

  it('closes the modal and aborts the request when the sidebar scope changes', () => {
    const runs = deferRuns()
    let goTo: (to: string) => void = () => {}
    function Navigator() {
      const navigate = useNavigate()
      goTo = navigate
      return null
    }
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/?cluster=cluster-a']}>
          <Navigator />
          <CveAffectedDeployments deployments={[DEPLOYMENT]} cveId="CVE-2024-0001" impactAnalysisEnabled />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    fireEvent.click(button('Analyze the impact on payments-api with AI'))
    fireEvent.click(button('Send data and analyze'))
    act(() => { goTo('/?cluster=cluster-b') })
    expect(runs[0].signal.aborted).toBe(true)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})
