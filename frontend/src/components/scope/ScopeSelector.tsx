import { Switch, Tooltip } from '@patternfly/react-core'
import { FilterIcon } from '@patternfly/react-icons'
import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { useNamespaces } from '../../api/namespaces'
import { useThresholds } from '../../api/settings'
import { useAuth } from '../../hooks/useAuth'
import { useScope } from '../../hooks/useScope'
import { SearchableScopeSelect } from './SearchableScopeSelect'

export function ScopeSelector() {
  const { t } = useTranslation()
  const { cluster, namespace, setScope, ignoreThresholds, setIgnoreThresholds } = useScope()
  const { data: nsList } = useNamespaces()
  const { isSecTeam } = useAuth()
  const { data: thresholds } = useThresholds()
  // Sec team never gets a threshold floor, and without configured thresholds there is nothing to ignore.
  const showThresholdSwitch = !isSecTeam && !!thresholds &&
    (thresholds.min_cvss_score > 0 || thresholds.min_epss_score > 0)

  const clusters = useMemo(() => {
    if (!nsList) return []
    return [...new Set(nsList.map(n => n.cluster_name))].sort()
  }, [nsList])

  const namespaces = useMemo(() => {
    if (!nsList) return []
    const filtered = cluster ? nsList.filter(n => n.cluster_name === cluster) : nsList
    return [...new Set(filtered.map(n => n.namespace))].sort()
  }, [nsList, cluster])

  const onClusterSelect = (selected: string | undefined) => {
    let newNs = namespace
    if (selected && nsList) {
      const nsInCluster = nsList.filter(n => n.cluster_name === selected).map(n => n.namespace)
      if (newNs && !nsInCluster.includes(newNs)) {
        newNs = undefined
      }
    }
    setScope(selected, newNs)
  }

  const onNsSelect = (selected: string | undefined) => {
    setScope(cluster, selected)
  }

  return (
    <div style={{ padding: '12px 16px 8px', display: 'flex', flexDirection: 'column', gap: 8 }}>
      <Tooltip content={t('scope.tooltip')}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.05em', opacity: 0.6 }}>
          <FilterIcon style={{ fontSize: 11 }} />
          {t('scope.title')}
        </div>
      </Tooltip>
      <SearchableScopeSelect
        options={clusters}
        value={cluster}
        allLabel={t('scope.allClusters')}
        searchPlaceholder={t('scope.searchClusters')}
        ariaLabel={t('scope.clusterLabel')}
        onSelect={onClusterSelect}
      />
      <SearchableScopeSelect
        options={namespaces}
        value={namespace}
        allLabel={t('scope.allNamespaces')}
        searchPlaceholder={t('scope.searchNamespaces')}
        ariaLabel={t('scope.namespaceLabel')}
        onSelect={onNsSelect}
      />
      {showThresholdSwitch && thresholds && (
        <Tooltip
          position="right"
          flipBehavior={['right', 'bottom']}
          content={t('scope.ignoreThresholdsTooltip', {
            cvss: thresholds.min_cvss_score.toFixed(1),
            epss: (thresholds.min_epss_score * 100).toFixed(0),
          })}
        >
          <Switch
            id="scope-ignore-thresholds"
            label={t('scope.ignoreThresholds')}
            isChecked={ignoreThresholds}
            onChange={(_event, checked) => setIgnoreThresholds(checked)}
            style={{ fontSize: 13 }}
          />
        </Tooltip>
      )}
    </div>
  )
}
