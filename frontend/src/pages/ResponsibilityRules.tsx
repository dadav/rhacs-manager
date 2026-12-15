import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Alert, Button, Checkbox, Flex, PageSection, SearchInput, Stack, Title } from '@patternfly/react-core'
import { useChangeRule, useInventory, useRules } from '../api/responsibilities'
import { BulkResponsibilityModal } from '../components/BulkResponsibilityModal'
import { FilteredListPagination, FilteredListToolbar } from '../components/common/FilteredListControls'
import { SearchableScopeSelect } from '../components/scope/SearchableScopeSelect'
import { useFilteredPagination } from '../hooks/useFilteredPagination'
import type { BulkAssignResult, ResponsibilityRule, ResponsibilityWorkload } from '../types'

function identity(workload: ResponsibilityWorkload) {
  return JSON.stringify([workload.cluster_name, workload.namespace, workload.deployment_id])
}

function sortedUnique(values: string[]) {
  return [...new Set(values)].sort((a, b) => a.localeCompare(b))
}

function ruleSearchValues(rule: ResponsibilityRule) {
  return [rule.cluster_name, rule.namespace, rule.deployment_name, rule.deployment_id, ...rule.repositories]
}

function WorkloadName({ workload }: { workload: ResponsibilityWorkload }) {
  return <div style={{ overflowWrap: 'anywhere' }}>
    <strong>{workload.cluster_name}/{workload.namespace}/{workload.deployment_name}</strong>
    <div><code>{workload.deployment_id}</code></div>
  </div>
}

export function ResponsibilityRules() {
  const { t } = useTranslation()
  const [query, setQuery] = useState('')
  const [search, setSearch] = useState('')
  const [editor, setEditor] = useState<{ workload: ResponsibilityWorkload; rule?: ResponsibilityRule }>()
  const [selected, setSelected] = useState<string[]>([])
  const [deleting, setDeleting] = useState<ResponsibilityRule>()
  const [bulkOpen, setBulkOpen] = useState(false)
  const [bulkResult, setBulkResult] = useState<BulkAssignResult>()
  const [clusterFilter, setClusterFilter] = useState<string>()
  const [namespaceFilter, setNamespaceFilter] = useState<string>()
  const rules = useRules()
  const inventory = useInventory(search)
  const change = useChangeRule()
  // The inventory always matches against all rules, never only the visible page.
  const existing = new Map(rules.data?.map(rule => [identity(rule), rule]))
  const error = change.error ?? rules.error ?? inventory.error
  const disabled = change.isPending || rules.isError || rules.isPending

  // Selections that no longer match any rule (for example after a deletion) count as "all".
  const allRules = rules.data ?? []
  const clusterOptions = sortedUnique(allRules.map(rule => rule.cluster_name))
  const cluster = clusterFilter && clusterOptions.includes(clusterFilter) ? clusterFilter : undefined
  const namespaceOptions = sortedUnique(allRules
    .filter(rule => !cluster || rule.cluster_name === cluster)
    .map(rule => rule.namespace))
  const namespace = namespaceFilter && namespaceOptions.includes(namespaceFilter) ? namespaceFilter : undefined
  const scopedRules = allRules.filter(rule =>
    (!cluster || rule.cluster_name === cluster) && (!namespace || rule.namespace === namespace))
  const list = useFilteredPagination(scopedRules, ruleSearchValues)
  // The count compares matches with all confirmed rules, not only those in the selected cluster and namespace.
  const ruleList = { ...list, totalCount: allRules.length }
  const isFiltered = !!(list.search.trim() || cluster || namespace)
  const listLabel = t('ownership.confirmed')

  function selectCluster(value: string | undefined) {
    setClusterFilter(value)
    if (value && !allRules.some(rule => rule.cluster_name === value && rule.namespace === namespace)) {
      setNamespaceFilter(undefined)
    }
    list.setPage(1)
  }

  function selectNamespace(value: string | undefined) {
    setNamespaceFilter(value)
    list.setPage(1)
  }

  function resetFilters() {
    setClusterFilter(undefined)
    setNamespaceFilter(undefined)
    list.setSearch('')
  }

  function edit(workload: ResponsibilityWorkload, rule?: ResponsibilityRule) {
    change.reset()
    setBulkResult(undefined)
    setDeleting(undefined)
    setSelected(workload.repositories.filter(repo => rule?.repositories.includes(repo)))
    setEditor({ workload, rule })
  }

  function close() {
    setEditor(undefined)
    setDeleting(undefined)
  }

  function bulkDone(result: BulkAssignResult) {
    change.reset()
    setBulkOpen(false)
    setBulkResult(result)
  }

  return <PageSection>
    <Stack hasGutter>
      <Title headingLevel="h1">{t('ownership.title')}</Title>
      <p>{t('ownership.description')}</p>
      {error && <Alert isInline variant="danger" title={error.message} />}
      {change.isSuccess && <Alert isInline variant="success" title={t('ownership.saved')} />}
      {bulkResult && <Alert isInline variant="success" title={t('ownership.bulk.saved', { created: bulkResult.created, extended: bulkResult.extended })} />}
      {bulkOpen && <BulkResponsibilityModal onClose={() => setBulkOpen(false)} onDone={bulkDone} />}
      {editor ? <>
        <WorkloadName workload={editor.workload} />
        <fieldset disabled={disabled}>
          <legend>{t('ownership.selection')}</legend>
          {editor.workload.repositories.map((repo, index) => <Checkbox key={repo} id={`repo-${index}`}
            label={repo} isChecked={selected.includes(repo)} onChange={(_, checked) =>
              setSelected(previous => checked ? [...previous, repo] : previous.filter(value => value !== repo))} />)}
        </fieldset>
        {!!editor.rule?.missing_repositories.length && <Alert isInline variant="warning" title={t('ownership.removed')}>
          {editor.rule.missing_repositories.join(', ')}
        </Alert>}
        <Flex>
          <Button isDisabled={disabled || !selected.length || selected.length > 100} onClick={() =>
            change.mutate({ action: 'save', ...editor, repositories: selected }, { onSettled: close })}>
            {t('ownership.confirm', { count: selected.length })}
          </Button>
          <Button variant="link" isDisabled={change.isPending} onClick={close}>{t('common.cancel')}</Button>
        </Flex>
      </> : deleting ? <>
        <WorkloadName workload={deleting} />
        <p>{t('ownership.deletePrompt')}</p>
        <Flex>
          <Button variant="danger" isDisabled={disabled} onClick={() => change.mutate({ action: 'delete', rule: deleting }, { onSettled: close })}>
            {t('common.delete')}
          </Button>
          <Button variant="link" isDisabled={change.isPending} onClick={close}>{t('common.cancel')}</Button>
        </Flex>
      </> : <>
        <Flex justifyContent={{ default: 'justifyContentSpaceBetween' }} alignItems={{ default: 'alignItemsCenter' }}>
          <Title headingLevel="h2">{t('ownership.confirmed')}</Title>
          <Button variant="secondary" isDisabled={disabled} onClick={() => { setBulkResult(undefined); setBulkOpen(true) }}>
            {t('ownership.bulk.open')}
          </Button>
        </Flex>
        {rules.isPending && <p>{t('common.loading')}</p>}
        {rules.data?.length === 0 && <p>{t('ownership.empty')}</p>}
        {allRules.length > 0 && <>
          <Flex spaceItems={{ default: 'spaceItemsSm' }} alignItems={{ default: 'alignItemsCenter' }}>
            <SearchableScopeSelect options={clusterOptions} value={cluster} allLabel={t('ownership.rules.allClusters')}
              searchPlaceholder={t('ownership.rules.searchClusters')} ariaLabel={t('ownership.rules.cluster')}
              onSelect={selectCluster} />
            <SearchableScopeSelect options={namespaceOptions} value={namespace} allLabel={t('ownership.rules.allNamespaces')}
              searchPlaceholder={t('ownership.rules.searchNamespaces')} ariaLabel={t('ownership.rules.namespace')}
              onSelect={selectNamespace} />
            {isFiltered && <Button variant="link" onClick={resetFilters}>{t('ownership.rules.reset')}</Button>}
          </Flex>
          <FilteredListToolbar list={ruleList} id="responsibility-rules" label={listLabel}
            placeholder={t('ownership.rules.search')} />
          {list.filteredCount === 0 && <p className="filtered-list-empty">{t('ownership.rules.noMatches')}</p>}
        </>}
        {list.pageItems.map(rule => <Flex key={rule.id} justifyContent={{ default: 'justifyContentSpaceBetween' }}>
          <div>
            <WorkloadName workload={rule} />
            {rule.repositories.map(repo => <div key={repo} style={{ overflowWrap: 'anywhere' }}>{repo}
              {rule.missing_repositories.includes(repo) && <strong> · {t('ownership.missing')}</strong>}
            </div>)}
          </div>
          <Flex>
            <Button variant="secondary" isDisabled={disabled || rule.deployment_missing} onClick={() => {
              setSearch(rule.deployment_id); setQuery(rule.deployment_id)
            }}>{t('ownership.preview')}</Button>
            <Button variant="link" isDanger isDisabled={disabled} onClick={() => setDeleting(rule)}>{t('common.delete')}</Button>
          </Flex>
        </Flex>)}
        <FilteredListPagination list={ruleList} id="responsibility-rules" label={listLabel} position="bottom" />
        <Title headingLevel="h2">{t('ownership.inventory')}</Title>
        <SearchInput aria-label={t('ownership.search')} placeholder={t('ownership.search')} value={query}
          onChange={(_, value) => setQuery(value)} onSearch={(_, value) => setSearch(value.trim())}
          onClear={() => { setSearch(''); setQuery('') }} />
        {inventory.isPending && <p>{t('common.loading')}</p>}
        {inventory.data?.length === 0 && <p>{t('ownership.noResults')}</p>}
        {inventory.data?.length === 50 && <p>{t('ownership.limit')}</p>}
        {inventory.data?.map(workload => {
          const rule = existing.get(identity(workload))
          return <Flex key={identity(workload)} justifyContent={{ default: 'justifyContentSpaceBetween' }}>
            <div style={{ overflowWrap: 'anywhere' }}>
              <WorkloadName workload={workload} />
              {workload.repositories.join(', ')}
            </div>
            <Button variant="secondary" isDisabled={disabled || inventory.isError || !workload.repositories.length}
              onClick={() => edit(workload, rule)}>{t(rule ? 'common.edit' : 'ownership.select')}</Button>
          </Flex>
        })}
      </>}
    </Stack>
  </PageSection>
}
