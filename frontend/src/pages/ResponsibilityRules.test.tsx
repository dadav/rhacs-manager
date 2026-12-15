import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { availableTargets } from '../components/remediationTargets'
import type { ResponsibilityRule, ResponsibilityWorkload } from '../types'
import { ResponsibilityRules } from './ResponsibilityRules'

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }))
vi.mock('../api/client', () => ({
  ApiRequestError: class extends Error {}, api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
}))

const workload = { namespace: 'a', cluster_name: 'east', deployment_id: 'dep1', deployment_name: 'grafana', repositories: ['registry/grafana', 'registry/sidecar', 'registry/agent'] }

function makeRule(index: number, cluster = 'east', namespace = 'ns-a'): ResponsibilityRule {
  const id = String(index).padStart(2, '0')
  return {
    id: `rule-${id}`, responsibility_key: `rule:${id}`, cluster_name: cluster, namespace, deployment_id: `dep-${id}`,
    deployment_name: `app-${id}`, repositories: [`registry/image-${id}`], version: 1, created_by_name: null,
    created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z', deployment_missing: false, missing_repositories: [],
  }
}

// Rules 1-15 in east/ns-a, 16-20 in west/ns-b, 21-25 in west/ns-c.
const manyRules = Array.from({ length: 25 }, (_, index) => {
  const number = index + 1
  if (number <= 15) return makeRule(number)
  return makeRule(number, 'west', number <= 20 ? 'ns-b' : 'ns-c')
})

function renderRules(getRules: () => ResponsibilityRule[], inventory: ResponsibilityWorkload[] = []) {
  vi.mocked(api.get).mockImplementation(async path => path.includes('/inventory') ? inventory : getRules())
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><ResponsibilityRules /></QueryClientProvider>)
}

function ruleShown(name: string) {
  return screen.queryByText(name) !== null
}

function nextPage() {
  fireEvent.click(screen.getAllByRole('button', { name: 'listControls.pagination.next' })[0])
}

function searchRules(value: string) {
  fireEvent.change(screen.getByRole('textbox', { name: 'listControls.search' }), { target: { value } })
}

function chooseOption(toggleName: string, option: string) {
  fireEvent.click(screen.getByRole('button', { name: toggleName }))
  fireEvent.click(screen.getByRole('option', { name: option }))
}

function optionNames() {
  return screen.queryAllByRole('option').map(option => option.textContent)
}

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

it('pages rules client-side and finds matches in every field on other pages', async () => {
  renderRules(() => manyRules)
  expect(await screen.findByText('east/ns-a/app-01')).toBeInTheDocument()
  expect(ruleShown('west/ns-b/app-20')).toBe(true)
  expect(ruleShown('west/ns-c/app-21')).toBe(false)
  const requests = vi.mocked(api.get).mock.calls.length

  nextPage()
  expect(ruleShown('west/ns-c/app-21')).toBe(true)
  expect(ruleShown('east/ns-a/app-01')).toBe(false)
  searchRules('APP-')
  expect(ruleShown('east/ns-a/app-01')).toBe(true)
  expect(ruleShown('west/ns-c/app-21')).toBe(false)

  const cases: [string, string][] = [
    ['west', 'west/ns-b/app-16'], ['NS-C', 'west/ns-c/app-21'], ['app-23', 'west/ns-c/app-23'],
    ['DEP-24', 'west/ns-c/app-24'], ['registry/image-25', 'west/ns-c/app-25'],
  ]
  for (const [term, expected] of cases) {
    searchRules(term)
    expect(ruleShown(expected)).toBe(true)
    expect(ruleShown('east/ns-a/app-01')).toBe(false)
  }

  searchRules('')
  nextPage()
  fireEvent.click(screen.getAllByRole('button', { name: 'listControls.pagination.options' })[0])
  fireEvent.click(screen.getByRole('menuitem', { name: '10 listControls.pagination.perPage' }))
  expect(ruleShown('east/ns-a/app-01')).toBe(true)
  expect(ruleShown('east/ns-a/app-10')).toBe(true)
  expect(ruleShown('east/ns-a/app-11')).toBe(false)
  expect(vi.mocked(api.get).mock.calls.length).toBe(requests)
}, 15000)

it('combines cluster, namespace and search filters and resets them together', async () => {
  renderRules(() => manyRules)
  expect(await screen.findByText('east/ns-a/app-01')).toBeInTheDocument()
  const requests = vi.mocked(api.get).mock.calls.length
  nextPage()

  chooseOption('ownership.rules.cluster: ownership.rules.allClusters', 'west')
  expect(ruleShown('west/ns-b/app-16')).toBe(true)
  expect(ruleShown('east/ns-a/app-01')).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: 'ownership.rules.namespace: ownership.rules.allNamespaces' }))
  expect(optionNames()).toEqual(['ownership.rules.allNamespaces', 'ns-b', 'ns-c'])
  fireEvent.click(screen.getByRole('option', { name: 'ns-c' }))
  expect(ruleShown('west/ns-c/app-21')).toBe(true)
  expect(ruleShown('west/ns-b/app-16')).toBe(false)

  searchRules('app-22')
  expect(ruleShown('west/ns-c/app-22')).toBe(true)
  expect(ruleShown('west/ns-c/app-21')).toBe(false)

  chooseOption('ownership.rules.cluster: west', 'east')
  expect(screen.getByRole('button', { name: 'ownership.rules.namespace: ownership.rules.allNamespaces' })).toBeInTheDocument()
  expect(screen.getByText('ownership.rules.noMatches')).toBeInTheDocument()

  fireEvent.click(screen.getByRole('button', { name: 'ownership.rules.reset' }))
  expect(screen.getByRole('textbox', { name: 'listControls.search' })).toHaveValue('')
  expect(ruleShown('east/ns-a/app-01')).toBe(true)
  expect(ruleShown('west/ns-b/app-20')).toBe(true)
  expect(screen.queryByRole('button', { name: 'ownership.rules.reset' })).not.toBeInTheDocument()
  expect(vi.mocked(api.get).mock.calls.length).toBe(requests)
}, 15000)

it('distinguishes an empty rule list from a search without matches', async () => {
  renderRules(() => [])
  expect(await screen.findByText('ownership.empty')).toBeInTheDocument()
  expect(screen.queryByRole('textbox', { name: 'listControls.search' })).not.toBeInTheDocument()
  expect(screen.queryByText('ownership.rules.noMatches')).not.toBeInTheDocument()
})

it('shows the no-match state with a reset when the search finds nothing', async () => {
  renderRules(() => manyRules)
  expect(await screen.findByText('east/ns-a/app-01')).toBeInTheDocument()
  searchRules('does-not-exist')
  expect(screen.getByText('ownership.rules.noMatches')).toBeInTheDocument()
  expect(screen.queryByText('ownership.empty')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'ownership.rules.reset' }))
  expect(ruleShown('east/ns-a/app-01')).toBe(true)
})

it('falls back to the last valid page after deleting the only rule on the last page', async () => {
  let current = manyRules.slice(0, 21)
  vi.mocked(api.delete).mockImplementation(async () => {
    current = current.slice(0, 20)
    return undefined
  })
  renderRules(() => current)
  expect(await screen.findByText('east/ns-a/app-01')).toBeInTheDocument()
  nextPage()
  expect(ruleShown('west/ns-c/app-21')).toBe(true)
  await waitFor(() => expect(screen.getByRole('button', { name: 'common.delete' })).toBeEnabled())
  fireEvent.click(screen.getByRole('button', { name: 'common.delete' }))
  fireEvent.click(screen.getByRole('button', { name: 'common.delete' }))
  await waitFor(() => expect(api.delete).toHaveBeenCalledWith('/responsibility-rules/rule-21?version=1'))
  expect(await screen.findByText('east/ns-a/app-01')).toBeInTheDocument()
  expect(ruleShown('west/ns-c/app-21')).toBe(false)
  expect(screen.getAllByRole('button', { name: 'listControls.pagination.next' })[0]).toBeDisabled()
})

it('keeps filtered-out rules editable from the inventory', async () => {
  const eastRule = makeRule(1)
  const westRule = makeRule(2, 'west', 'ns-b')
  const westWorkload = {
    cluster_name: 'west', namespace: 'ns-b', deployment_id: 'dep-02', deployment_name: 'app-02', repositories: ['registry/image-02'],
  }
  renderRules(() => [eastRule, westRule], [westWorkload])
  expect(await screen.findByText('east/ns-a/app-01')).toBeInTheDocument()
  chooseOption('ownership.rules.cluster: ownership.rules.allClusters', 'east')
  const edit = await screen.findByRole('button', { name: 'common.edit' })
  expect(screen.getAllByText('west/ns-b/app-02')).toHaveLength(1)
  await waitFor(() => expect(edit).toBeEnabled())
  fireEvent.click(edit)
  expect(screen.getByLabelText('registry/image-02')).toBeChecked()
})
