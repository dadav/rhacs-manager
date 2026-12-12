import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { availableTargets } from '../components/remediationTargets'
import { ResponsibilityRules } from './ResponsibilityRules'

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }))
vi.mock('../api/client', () => ({ ApiRequestError: class extends Error {}, api: { get: vi.fn(), post: vi.fn() } }))

const workload = { namespace: 'a', cluster_name: 'east', deployment_id: 'dep1', deployment_name: 'grafana', repositories: ['registry/grafana', 'registry/sidecar', 'registry/agent'] }

it('requires explicit selection and posts only the confirmed repositories', async () => {
  vi.mocked(api.get).mockImplementation(async path => path.includes('/inventory') ? [workload] : [])
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><ResponsibilityRules /></QueryClientProvider>)
  fireEvent.click(await screen.findByRole('button', { name: 'ownership.select' }))
  const confirm = screen.getByRole('button', { name: 'ownership.confirm' })
  expect(confirm).toBeDisabled()
  fireEvent.click(screen.getByLabelText('registry/grafana'))
  fireEvent.click(screen.getByLabelText('registry/agent'))
  fireEvent.click(confirm)
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/responsibility-rules', {
    namespace: 'a', cluster_name: 'east', deployment_id: 'dep1', repositories: ['registry/grafana', 'registry/agent'],
  }))
  expect(await screen.findByText('ownership.saved')).toBeInTheDocument()
})

it('opens the bulk assignment dialog from the rules page', async () => {
  vi.mocked(api.get).mockImplementation(async () => [])
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><ResponsibilityRules /></QueryClientProvider>)
  const open = await screen.findByRole('button', { name: 'ownership.bulk.open' })
  await waitFor(() => expect(open).toBeEnabled())
  fireEvent.click(open)
  expect(await screen.findByRole('dialog')).toBeInTheDocument()
  expect(screen.getByText('ownership.bulk.searchHint')).toBeInTheDocument()
})

it('excludes unknown, duplicate and covered targets but retains platform work in the same namespace', () => {
  const platform = { ...workload, responsibility_key: 'rule:1' }
  const unknown = { ...workload, responsibility_key: null }
  expect(availableTargets([unknown])).toEqual([])
  expect(availableTargets([workload, platform, platform, unknown], [workload])).toEqual([platform])
})
