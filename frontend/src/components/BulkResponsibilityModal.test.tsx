import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, expect, it, vi } from 'vitest'
import { api, ApiRequestError } from '../api/client'
import type { RepositoryPreviewItem } from '../types'
import { BulkResponsibilityModal } from './BulkResponsibilityModal'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, options?: Record<string, unknown>) =>
      options ? `${key} ${Object.entries(options).map(([name, value]) => `${name}=${value}`).join(' ')}` : key,
  }),
}))
vi.mock('../api/client', () => {
  class ApiRequestError extends Error {
    readonly status: number
    constructor(status: number, message: string) {
      super(message)
      this.status = status
    }
  }
  return { ApiRequestError, api: { get: vi.fn(), post: vi.fn() } }
})

const REPO = 'registry:5000/obs/grafana'

function item(index: number, status: RepositoryPreviewItem['status'], cluster = 'east'): RepositoryPreviewItem {
  const ruled = status !== 'new'
  return {
    cluster_name: cluster, namespace: `ns-${String(index).padStart(2, '0')}`, deployment_id: `dep-${index}`,
    deployment_name: 'grafana', repositories: [REPO], status,
    rule_id: ruled ? `rule-${index}` : null, rule_version: ruled ? 1 : null,
  }
}

// 22 east rows (20 new, 2 extend, 1 assigned at index 0) and 3 new rows on west.
const ITEMS = [
  item(0, 'assigned'),
  ...Array.from({ length: 20 }, (_, i) => item(i + 1, 'new')),
  item(21, 'extend'),
  item(22, 'extend'),
  ...Array.from({ length: 3 }, (_, i) => item(30 + i, 'new', 'west')),
]

let previewItems: RepositoryPreviewItem[]

beforeEach(() => {
  vi.mocked(api.get).mockReset()
  vi.mocked(api.post).mockReset()
  previewItems = ITEMS
  vi.mocked(api.get).mockImplementation(async (path: string) => {
    if (path.startsWith('/responsibility-rules/repositories')) {
      return [{ repository: REPO, deployment_count: 26 }, { repository: `${REPO}-agent`, deployment_count: 1 }]
    }
    if (path.startsWith('/responsibility-rules/preview')) {
      const repository = decodeURIComponent(path.split('repository=')[1])
      return { repository, items: repository === REPO ? previewItems : [] }
    }
    throw new Error(`unexpected ${path}`)
  })
})

function renderModal() {
  const onDone = vi.fn()
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><BulkResponsibilityModal onClose={vi.fn()} onDone={onDone} /></QueryClientProvider>)
  return { onDone }
}

async function chooseRepository(repository = REPO) {
  fireEvent.change(screen.getByRole('textbox', { name: 'ownership.bulk.repositorySearch' }), { target: { value: 'graf' } })
  fireEvent.click(await screen.findByRole('button', { name: repository }))
  await screen.findByRole('grid', { name: 'ownership.bulk.previewTable' })
}

function assignButton() {
  return screen.getByRole('button', { name: /^ownership\.bulk\.assign/ })
}

function rowCheckbox(index: number, cluster = 'east') {
  const name = `${cluster}/ns-${String(index).padStart(2, '0')}/grafana`
  return screen.getByRole('checkbox', { name: `ownership.bulk.selectRow name=${name}` })
}

it('searches repositories and only queries after two characters', async () => {
  renderModal()
  expect(screen.getByText('ownership.bulk.searchHint')).toBeInTheDocument()
  fireEvent.change(screen.getByRole('textbox', { name: 'ownership.bulk.repositorySearch' }), { target: { value: 'g' } })
  await new Promise(resolve => setTimeout(resolve, 350))
  expect(api.get).not.toHaveBeenCalled()
  await chooseRepository()
  expect(api.get).toHaveBeenCalledWith('/responsibility-rules/repositories?q=graf')
  expect(api.get).toHaveBeenCalledWith(`/responsibility-rules/preview?repository=${encodeURIComponent(REPO)}`)
})

it('starts empty, keeps selection across pages and posts exactly the selected targets', async () => {
  const { onDone } = renderModal()
  vi.mocked(api.post).mockResolvedValue({ created: 1, extended: 1, unchanged: 0 })
  await chooseRepository()
  expect(assignButton()).toBeDisabled()
  expect(rowCheckbox(0)).toBeDisabled()

  fireEvent.click(rowCheckbox(1))
  fireEvent.click(screen.getByRole('button', { name: 'Go to next page' }))
  fireEvent.click(rowCheckbox(21))
  fireEvent.click(screen.getByRole('button', { name: 'Go to previous page' }))
  expect(rowCheckbox(1)).toBeChecked()
  expect(screen.getByText('ownership.bulk.summary new=1 extend=1 assigned=1')).toBeInTheDocument()
  expect(assignButton()).toHaveTextContent('ownership.bulk.assign count=2')

  fireEvent.click(assignButton())
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/responsibility-rules/bulk', {
    repository: REPO,
    targets: [
      { cluster_name: 'east', namespace: 'ns-01', deployment_id: 'dep-1', rule_id: null, rule_version: null },
      { cluster_name: 'east', namespace: 'ns-21', deployment_id: 'dep-21', rule_id: 'rule-21', rule_version: 1 },
    ],
  }))
  await waitFor(() => expect(onDone).toHaveBeenCalledWith({ created: 1, extended: 1, unchanged: 0 }))
})

it('distinguishes page selection from all filtered matches and filters by cluster and namespace', async () => {
  renderModal()
  await chooseRepository()
  fireEvent.click(screen.getByRole('checkbox', { name: 'ownership.bulk.selectPage' }))
  expect(screen.getByText('ownership.bulk.summary new=19 extend=0 assigned=1')).toBeInTheDocument()

  fireEvent.click(screen.getByRole('button', { name: 'ownership.bulk.clearSelection' }))
  fireEvent.change(screen.getByRole('combobox', { name: 'common.cluster' }), { target: { value: 'west' } })
  expect(screen.getAllByRole('row')).toHaveLength(4)
  fireEvent.click(screen.getByRole('button', { name: 'ownership.bulk.selectFiltered count=3' }))
  expect(assignButton()).toHaveTextContent('ownership.bulk.assign count=3')

  fireEvent.change(screen.getByRole('combobox', { name: 'common.namespace' }), { target: { value: 'ns-31' } })
  const rows = screen.getAllByRole('row')
  expect(rows).toHaveLength(2)
  expect(within(rows[1]).getByText('ns-31')).toBeInTheDocument()
  expect(assignButton()).toHaveTextContent('ownership.bulk.assign count=3')
})

it('resets the selection when the repository changes', async () => {
  renderModal()
  await chooseRepository()
  fireEvent.click(rowCheckbox(1))
  fireEvent.click(screen.getByRole('button', { name: 'ownership.bulk.changeRepository' }))
  await chooseRepository()
  expect(rowCheckbox(1)).not.toBeChecked()
  expect(assignButton()).toBeDisabled()
})

it('shows an empty preview for repositories without current deployments', async () => {
  renderModal()
  fireEvent.change(screen.getByRole('textbox', { name: 'ownership.bulk.repositorySearch' }), { target: { value: 'graf' } })
  fireEvent.click(await screen.findByRole('button', { name: `${REPO}-agent` }))
  expect(await screen.findByText('ownership.bulk.emptyPreview')).toBeInTheDocument()
})

it('on conflict blocks confirmation, reloads the preview and drops changed rows from the selection', async () => {
  renderModal()
  vi.mocked(api.post).mockRejectedValue(new ApiRequestError(409, 'changed since preview'))
  await chooseRepository()
  fireEvent.click(rowCheckbox(1))
  fireEvent.click(rowCheckbox(2))
  fireEvent.click(assignButton())
  expect(await screen.findByText('changed since preview')).toBeInTheDocument()
  expect(assignButton()).toBeDisabled()

  previewItems = ITEMS.map(row => row.deployment_id === 'dep-1' ? { ...row, status: 'extend', rule_id: 'r', rule_version: 1 } : row)
  fireEvent.click(screen.getByRole('button', { name: 'ownership.bulk.reload' }))
  await waitFor(() => expect(screen.queryByText('changed since preview')).not.toBeInTheDocument())
  await waitFor(() => expect(assignButton()).toHaveTextContent('ownership.bulk.assign count=1'))
  expect(rowCheckbox(1)).not.toBeChecked()
  expect(rowCheckbox(2)).toBeChecked()
})

it('blocks an oversized selection without silently truncating it', async () => {
  previewItems = Array.from({ length: 2001 }, (_, index) => item(index, 'new'))
  renderModal()
  await chooseRepository()
  fireEvent.click(screen.getByRole('button', { name: 'ownership.bulk.selectFiltered count=2001' }))
  expect(screen.getByText('ownership.bulk.selectionLimit limit=2000')).toBeInTheDocument()
  expect(assignButton()).toBeDisabled()
  fireEvent.click(rowCheckbox(1))
  expect(assignButton()).toBeEnabled()
})

it('keeps stale selections blocked if reloading after a conflict fails', async () => {
  renderModal()
  await chooseRepository()
  fireEvent.click(rowCheckbox(1))
  vi.mocked(api.post).mockRejectedValue(new ApiRequestError(409, 'changed since preview'))
  fireEvent.click(assignButton())
  await screen.findByText('changed since preview')
  vi.mocked(api.get).mockRejectedValueOnce(new Error('inventory down'))
  fireEvent.click(screen.getByRole('button', { name: 'ownership.bulk.reload' }))
  await screen.findByText('inventory down')
  expect(assignButton()).toBeDisabled()
})

it('shows inventory errors without offering a confirmation', async () => {
  vi.mocked(api.get).mockImplementation(async (path: string) => {
    if (path.startsWith('/responsibility-rules/repositories')) return [{ repository: REPO, deployment_count: 1 }]
    throw new Error('inventory down')
  })
  renderModal()
  fireEvent.change(screen.getByRole('textbox', { name: 'ownership.bulk.repositorySearch' }), { target: { value: 'graf' } })
  fireEvent.click(await screen.findByRole('button', { name: REPO }))
  expect(await screen.findByText('inventory down')).toBeInTheDocument()
  expect(assignButton()).toBeDisabled()
})
