import { useId, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Alert, AlertActionLink, Button, Checkbox, Flex, FormSelect, FormSelectOption, Label, Modal, ModalBody, ModalFooter,
  ModalHeader, Pagination, SearchInput, Spinner, Stack, Toolbar, ToolbarContent, ToolbarItem,
} from '@patternfly/react-core'
import { Table, Tbody, Td, Th, Thead, Tr } from '@patternfly/react-table'
import { useBulkAssign, useRepositoryPreview, useRepositorySuggestions } from '../api/responsibilities'
import { ApiRequestError } from '../api/client'
import { useDebounce } from '../hooks/useDebounce'
import type { BulkAssignResult, BulkAssignTarget, RepositoryPreviewItem } from '../types'
import { getErrorMessage } from '../utils/errors'

const MAX_TARGETS = 2000
const STATUS_COLOR = { new: 'blue', extend: 'teal', assigned: 'grey' } as const

/** Identity plus the rule state the preview saw, so a row whose rule changed drops out of the selection. */
export function selectionKey(item: RepositoryPreviewItem) {
  return JSON.stringify([item.cluster_name, item.namespace, item.deployment_id, item.rule_id, item.rule_version])
}

export function selectedTargets(items: RepositoryPreviewItem[], selection: Set<string>): RepositoryPreviewItem[] {
  return items.filter(item => item.status !== 'assigned' && selection.has(selectionKey(item)))
}

export function toTarget(item: RepositoryPreviewItem): BulkAssignTarget {
  return {
    cluster_name: item.cluster_name, namespace: item.namespace, deployment_id: item.deployment_id,
    rule_id: item.rule_id, rule_version: item.rule_version,
  }
}

function RepositoryPicker({ onSelect }: { onSelect: (repository: string) => void }) {
  const { t } = useTranslation()
  const [query, setQuery] = useState('')
  const search = useDebounce(query.trim(), 300)
  const suggestions = useRepositorySuggestions(search)
  return <Stack hasGutter>
    <SearchInput aria-label={t('ownership.bulk.repositorySearch')} placeholder={t('ownership.bulk.repositorySearch')}
      value={query} onChange={(_, value) => setQuery(value)} onClear={() => setQuery('')} />
    <div aria-live="polite">
      {search.length < 2 && <p>{t('ownership.bulk.searchHint')}</p>}
      {search.length >= 2 && suggestions.isPending && <Spinner size="md" aria-label={t('common.loading')} />}
      {suggestions.isError && <Alert isInline variant="danger" title={getErrorMessage(suggestions.error)} />}
      {suggestions.data?.length === 0 && <p>{t('ownership.bulk.noRepositories')}</p>}
    </div>
    {!!suggestions.data?.length && <ul aria-label={t('ownership.bulk.suggestions')}
      style={{ listStyle: 'none', padding: 0, margin: 0 }}>
      {suggestions.data.map(item => <li key={item.repository}>
        <Button variant="link" isInline onClick={() => onSelect(item.repository)}
          style={{ overflowWrap: 'anywhere', textAlign: 'left' }}>
          <code>{item.repository}</code>
        </Button>{' '}
        <span>{t('ownership.bulk.deploymentCount', { count: item.deployment_count })}</span>
      </li>)}
    </ul>}
  </Stack>
}

function PreviewStep({ repository, onChangeRepository, onClose, onDone }: {
  repository: string
  onChangeRepository: () => void
  onClose: () => void
  onDone: (result: BulkAssignResult) => void
}) {
  const { t } = useTranslation()
  const preview = useRepositoryPreview(repository)
  const assign = useBulkAssign()
  const [cluster, setCluster] = useState('')
  const [namespace, setNamespace] = useState('')
  const [page, setPage] = useState(1)
  const [perPage, setPerPage] = useState(20)
  const [selection, setSelection] = useState<Set<string>>(() => new Set())
  const items = useMemo(() => preview.data?.items ?? [], [preview.data])
  const clusters = [...new Set(items.map(item => item.cluster_name))].sort()
  const inCluster = items.filter(item => !cluster || item.cluster_name === cluster)
  const namespaces = [...new Set(inCluster.map(item => item.namespace))].sort()
  const filtered = inCluster.filter(item => !namespace || item.namespace === namespace)
  const currentPage = Math.min(page, Math.max(1, Math.ceil(filtered.length / perPage)))
  const pageItems = filtered.slice((currentPage - 1) * perPage, currentPage * perPage)
  const selected = selectedTargets(items, selection)
  const newCount = selected.filter(item => item.status === 'new').length
  const assignedCount = items.filter(item => item.status === 'assigned').length
  const pageSelectable = pageItems.filter(item => item.status !== 'assigned').map(selectionKey)
  const filteredSelectable = filtered.filter(item => item.status !== 'assigned').map(selectionKey)
  const pageSelectedCount = pageSelectable.filter(key => selection.has(key)).length
  const allPageSelected = pageSelectable.length > 0 && pageSelectedCount === pageSelectable.length
  const conflict = assign.error instanceof ApiRequestError && assign.error.status === 409
  const busy = assign.isPending || preview.isFetching

  function toggle(keys: string[], checked: boolean) {
    setSelection(current => {
      const next = new Set(current)
      keys.forEach(key => checked ? next.add(key) : next.delete(key))
      return next
    })
  }

  function reload() {
    assign.reset()
    void preview.refetch()
  }

  function submit() {
    assign.mutate({ repository, targets: selected.map(toTarget) }, { onSuccess: result => onDone(result) })
  }

  const toolbar = <Toolbar>
    <ToolbarContent>
      <ToolbarItem>
        <FormSelect aria-label={t('common.cluster')} value={cluster}
          onChange={(_, value) => { setCluster(value); setNamespace(''); setPage(1) }}>
          <FormSelectOption value="" label={t('ownership.bulk.allClusters')} />
          {clusters.map(value => <FormSelectOption key={value} value={value} label={value} />)}
        </FormSelect>
      </ToolbarItem>
      <ToolbarItem>
        <FormSelect aria-label={t('common.namespace')} value={namespace}
          onChange={(_, value) => { setNamespace(value); setPage(1) }}>
          <FormSelectOption value="" label={t('ownership.bulk.allNamespaces')} />
          {namespaces.map(value => <FormSelectOption key={value} value={value} label={value} />)}
        </FormSelect>
      </ToolbarItem>
      <ToolbarItem>
        <Button variant="secondary" isDisabled={!filteredSelectable.length || busy}
          onClick={() => toggle(filteredSelectable, true)}>
          {t('ownership.bulk.selectFiltered', { count: filteredSelectable.length })}
        </Button>
      </ToolbarItem>
      <ToolbarItem>
        <Button variant="link" isDisabled={!selection.size || busy} onClick={() => setSelection(new Set())}>
          {t('ownership.bulk.clearSelection')}
        </Button>
      </ToolbarItem>
      <ToolbarItem variant="pagination" align={{ default: 'alignEnd' }}>
        <Pagination isCompact itemCount={filtered.length} page={currentPage} perPage={perPage}
          onSetPage={(_, value) => setPage(value)} onPerPageSelect={(_, value) => { setPerPage(value); setPage(1) }} />
      </ToolbarItem>
    </ToolbarContent>
  </Toolbar>

  const table = <Table variant="compact" aria-label={t('ownership.bulk.previewTable')}>
    <Thead>
      <Tr>
        <Th screenReaderText={t('ownership.bulk.select')}>
          <Checkbox id="bulk-select-page" aria-label={t('ownership.bulk.selectPage')}
            isDisabled={!pageSelectable.length || busy}
            isChecked={allPageSelected ? true : pageSelectedCount ? null : false}
            onChange={(_, checked) => toggle(pageSelectable, checked)} />
        </Th>
        <Th>{t('common.cluster')}</Th>
        <Th>{t('common.namespace')}</Th>
        <Th>{t('common.deployment')}</Th>
        <Th>{t('ownership.bulk.status')}</Th>
      </Tr>
    </Thead>
    <Tbody>
      {pageItems.map(item => {
        const key = selectionKey(item)
        const name = `${item.cluster_name}/${item.namespace}/${item.deployment_name}`
        return <Tr key={key}>
          <Td>
            <Checkbox id={`bulk-select-${item.deployment_id}`} isDisabled={item.status === 'assigned' || busy}
              aria-label={t('ownership.bulk.selectRow', { name })}
              isChecked={item.status !== 'assigned' && selection.has(key)}
              onChange={(_, checked) => toggle([key], checked)} />
          </Td>
          <Td dataLabel={t('common.cluster')}>{item.cluster_name}</Td>
          <Td dataLabel={t('common.namespace')}>{item.namespace}</Td>
          <Td dataLabel={t('common.deployment')}>
            {item.deployment_name}<div><code>{item.deployment_id}</code></div>
          </Td>
          <Td dataLabel={t('ownership.bulk.status')}>
            <Label color={STATUS_COLOR[item.status]}>{t(`ownership.bulk.status_${item.status}`)}</Label>
          </Td>
        </Tr>
      })}
    </Tbody>
  </Table>

  return <>
    <ModalBody>
      <Stack hasGutter>
        <Flex alignItems={{ default: 'alignItemsCenter' }}>
          <span>{t('ownership.bulk.repository')}</span>
          <code style={{ overflowWrap: 'anywhere' }}>{repository}</code>
          <Button variant="link" isInline onClick={onChangeRepository}>{t('ownership.bulk.changeRepository')}</Button>
        </Flex>
        {preview.isPending && <Spinner size="lg" aria-label={t('common.loading')} />}
        {preview.isError && <Alert isInline variant="danger" title={getErrorMessage(preview.error)}
          actionLinks={<AlertActionLink onClick={() => void preview.refetch()}>{t('ownership.bulk.reload')}</AlertActionLink>} />}
        {preview.isSuccess && !items.length && <p>{t('ownership.bulk.emptyPreview')}</p>}
        {!!items.length && toolbar}
        {!!items.length && (filtered.length ? table : <p>{t('common.noFilterResults')}</p>)}
        {!!items.length && <div aria-live="polite">
          <strong>
            {t('ownership.bulk.summary', { new: newCount, extend: selected.length - newCount, assigned: assignedCount })}
          </strong>
        </div>}
        {selected.length > MAX_TARGETS && <Alert isInline variant="warning"
          title={t('ownership.bulk.selectionLimit', { limit: MAX_TARGETS })} />}
        {conflict && <Alert isInline variant="warning" title={getErrorMessage(assign.error)}
          actionLinks={<AlertActionLink onClick={reload}>{t('ownership.bulk.reload')}</AlertActionLink>} />}
        {assign.isError && !conflict && <Alert isInline variant="danger" title={getErrorMessage(assign.error)} />}
      </Stack>
    </ModalBody>
    <ModalFooter>
      <Button variant="primary" isDisabled={!selected.length || selected.length > MAX_TARGETS || busy || conflict || !preview.isSuccess} isLoading={assign.isPending}
        onClick={submit}>
        {t('ownership.bulk.assign', { count: selected.length })}
      </Button>
      <Button variant="link" onClick={onClose}>{t('common.cancel')}</Button>
    </ModalFooter>
  </>
}

export function BulkResponsibilityModal({ onClose, onDone }: {
  onClose: () => void
  onDone: (result: BulkAssignResult) => void
}) {
  const { t } = useTranslation()
  const titleId = useId()
  const [repository, setRepository] = useState<string | null>(null)
  return <Modal isOpen variant="large" onClose={onClose} aria-labelledby={titleId}>
    <ModalHeader title={t('ownership.bulk.title')} labelId={titleId} description={t('ownership.bulk.description')} />
    {repository === null ? <>
      <ModalBody><RepositoryPicker onSelect={setRepository} /></ModalBody>
      <ModalFooter><Button variant="link" onClick={onClose}>{t('common.cancel')}</Button></ModalFooter>
    </> : <PreviewStep key={repository} repository={repository} onChangeRepository={() => setRepository(null)}
      onClose={onClose} onDone={onDone} />}
  </Modal>
}
