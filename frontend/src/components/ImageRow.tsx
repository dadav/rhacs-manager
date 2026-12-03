import { CveAliasBadges } from './common/CveAliasBadges'
import { ThreatSignalLabels } from './common/ThreatSignalLabels'
import { Spinner } from '@patternfly/react-core'
import { Table, Thead, Tbody, Tr, Th, Td } from '@patternfly/react-table'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useScopedLink } from '../hooks/useScope'
import { useCvesForImage } from '../api/cves'
import { EpssBadge } from '../components/common/EpssBadge'
import { SeverityBadge } from '../components/common/SeverityBadge'
import type { ImageCveGroup } from '../types'
import type { ScopeParams } from '../hooks/useScope'
import { SEVERITY_COLORS, FIXABLE_COLOR, BRAND_BLUE } from '../tokens'
import { formatCvss, formatDate } from '../utils/format'

// Must match the header column count in the image view of pages/CveList.tsx.
const IMAGE_TABLE_COLUMNS = 8

// Order is Critical / High / Medium / Low, matching the cves.imageGroupSeverityCounts header.
const SEVERITY_COUNT_FIELDS = [
  { key: 'critical_cves', color: SEVERITY_COLORS.critical },
  { key: 'high_cves', color: SEVERITY_COLORS.important },
  { key: 'medium_cves', color: SEVERITY_COLORS.moderate },
  { key: 'low_cves', color: SEVERITY_COLORS.unknown },
] as const

export function ImageRow({ group, scope, filters }: { group: ImageCveGroup; scope: ScopeParams; filters: Record<string, string | number | boolean | undefined> }) {
  const scopedLink = useScopedLink()
  const { t, i18n } = useTranslation()
  const [expanded, setExpanded] = useState(false)
  // Digests are not unique per row (several pull specs can share one), so the control id comes from useId.
  const expandId = useId()
  const { data: cves, isLoading } = useCvesForImage(expanded ? group.image_id : '', scope, filters)

  return (
    <>
      <Tr>
        <Td
          expand={{
            rowIndex: 0,
            isExpanded: expanded,
            onToggle: () => setExpanded(!expanded),
            expandId,
          }}
          aria-label={expanded ? t('cves.collapseRow') : t('cves.expandRow')}
        />
        <Td style={{ fontFamily: 'monospace', fontSize: 12, maxWidth: 360, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={group.image_name}>
          <Link
            to={scopedLink(`/images/${encodeURIComponent(group.image_id)}`)}
            style={{ color: BRAND_BLUE }}
          >
            {group.image_name}
          </Link>
        </Td>
        <Td style={{ textAlign: 'right', fontWeight: 600 }}>{group.total_cves}</Td>
        <Td style={{ whiteSpace: 'nowrap' }} data-testid="image-severity-counts">
          {SEVERITY_COUNT_FIELDS.map(({ key, color }, i) => (
            <span key={key}>
              {i > 0 && <span style={{ color: 'var(--pf-t--global--text--color--subtle)' }}> / </span>}
              <span style={{ color }}>{group[key] || '–'}</span>
            </span>
          ))}
        </Td>
        <Td><EpssBadge value={group.max_epss} /></Td>
        <Td style={{ textAlign: 'right' }}>
          {group.fixable_cves > 0 ? (
            <span style={{ color: FIXABLE_COLOR }}>{group.fixable_cves}</span>
          ) : '–'}
        </Td>
        <Td style={{ textAlign: 'right' }}>{group.affected_deployments}</Td>
        <Td style={{ fontSize: 11, maxWidth: 160, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={group.namespaces.join(', ')}>
          {group.namespaces.join(', ')}
        </Td>
      </Tr>
      {expanded && (
        <Tr>
          <Td colSpan={IMAGE_TABLE_COLUMNS} style={{ padding: 0 }}>
            <div style={{ padding: '8px 16px 12px 40px', background: 'var(--pf-t--global--background--color--secondary--default)' }}>
              {group.fixable_cves > 0 && (
                <div style={{
                  padding: '6px 12px', marginBottom: 8, fontSize: 12, fontWeight: 600,
                  background: `rgba(30, 143, 25, 0.1)`, color: FIXABLE_COLOR,
                  borderRadius: 4, display: 'inline-block',
                }}>
                  {t('cves.imageGroupFixHint', { count: group.fixable_cves })}
                </div>
              )}
              {isLoading ? (
                <Spinner size="md" aria-label={t('common.loading')} />
              ) : !cves?.length ? (
                <div style={{ color: SEVERITY_COLORS.unknown, fontSize: 13 }}>{t('cves.imageGroupNoCves')}</div>
              ) : (
                <Table variant="compact" isStickyHeader style={{ fontSize: 12 }}>
                  <Thead>
                    <Tr>
                      <Th>{t('cves.cveId')}</Th>
                      <Th>{t('cves.severity')}</Th>
                      <Th>{t('cves.cvss')}</Th>
                      <Th>{t('cves.epss')}</Th>
                      <Th>{t('cves.fixable')}</Th>
                      <Th>{t('cves.fixVersion')}</Th>
                      <Th>{t('cves.affectedDeployments')}</Th>
                      <Th>{t('cves.firstSeen')}</Th>
                    </Tr>
                  </Thead>
                  <Tbody>
                    {cves.map(cve => (
                      <Tr key={cve.cve_id}>
                        <Td>
                          <Link to={scopedLink(`/vulnerabilities/${cve.cve_id}`)} style={{ fontFamily: 'monospace', color: BRAND_BLUE }}>
                            {cve.cve_id}<CveAliasBadges aliases={cve.aliases} />
                          </Link>
                          <ThreatSignalLabels isKev={cve.is_kev} knownRansomwareCampaign={cve.known_ransomware_campaign} />
                        </Td>
                        <Td><SeverityBadge severity={cve.severity} /></Td>
                        <Td style={{ fontWeight: cve.cvss >= 9 ? 700 : 400, color: cve.cvss >= 9 ? SEVERITY_COLORS.important : 'inherit' }}>
                          {formatCvss(cve.cvss)}
                        </Td>
                        <Td><EpssBadge value={cve.epss_probability} /></Td>
                        <Td>
                          {cve.fixable
                            ? <span style={{ color: FIXABLE_COLOR }} role="img" aria-label={t('cves.fixable')}>✓</span>
                            : <span style={{ color: SEVERITY_COLORS.unknown }} role="img" aria-label={t('cves.notFixable')}>✗</span>}
                        </Td>
                        <Td style={{ fontFamily: 'monospace', fontSize: 11 }}>{cve.fixed_by ?? '–'}</Td>
                        <Td style={{ textAlign: 'right' }}>{cve.affected_deployments}</Td>
                        <Td style={{ fontSize: 11, color: SEVERITY_COLORS.unknown }}>
                          {formatDate(cve.first_seen, i18n.language)}
                        </Td>
                      </Tr>
                    ))}
                  </Tbody>
                </Table>
              )}
            </div>
          </Td>
        </Tr>
      )}
    </>
  )
}
