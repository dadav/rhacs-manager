import { Label } from '@patternfly/react-core'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { STATUS_COLORS } from '../tokens'
import { RiskStatus } from '../types'
import type { AffectedDeployment, CveRiskAcceptanceSummary, RiskScopeMode, RiskScopeTarget } from '../types'

interface CveRiskAcceptanceListProps {
  acceptances: CveRiskAcceptanceSummary[]
  deployments: AffectedDeployment[]
  currentUserId: string | undefined
  scopedLink: (to: string) => string
}

function targetLabel(target: RiskScopeTarget, deploymentNames: Map<string, string>): string {
  const location = `${target.cluster_name}/${target.namespace}`
  if (target.deployment_id) {
    // Deployments outside the current view fall back to their id so the target stays identifiable.
    return `${location} - ${deploymentNames.get(target.deployment_id) ?? target.deployment_id}`
  }
  if (target.image_name) {
    return `${location} - ${target.image_name}`
  }
  return location
}

/** Compact list of the visible active risk acceptances of one CVE. Only own approved ones are editable. */
export function CveRiskAcceptanceList({ acceptances, deployments, currentUserId, scopedLink }: CveRiskAcceptanceListProps) {
  const { t } = useTranslation()
  const deploymentNames = new Map(deployments.map((d) => [d.deployment_id, d.deployment_name]))
  const scopeModeLabels: Record<RiskScopeMode, string> = {
    all: t('riskAcceptance.scopeAll'),
    namespace: t('riskAcceptance.scopeNamespace'),
    image: t('riskAcceptance.scopeImage'),
    deployment: t('riskAcceptance.scopeDeployment'),
  }
  const statusLabels: Record<RiskStatus, string> = {
    [RiskStatus.requested]: t('status.requested'),
    [RiskStatus.approved]: t('status.approved'),
    [RiskStatus.rejected]: t('status.rejected'),
    [RiskStatus.expired]: t('status.expired'),
  }

  return (
    <div>
      <p style={{ fontSize: 13, color: '#6a6e73', marginBottom: 8 }}>
        {t('cveDetail.activeRiskAcceptances', { count: acceptances.length })}
      </p>
      <ul style={{ listStyle: 'none', margin: 0, padding: 0 }}>
        {acceptances.map((ra, i) => {
          const canEdit = ra.status === RiskStatus.approved && ra.created_by === currentUserId
          return (
            <li
              key={ra.id}
              style={{
                padding: '6px 0',
                borderTop: i > 0 ? '1px solid var(--pf-t--global--border--color--default)' : undefined,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <Label isCompact style={{ background: STATUS_COLORS[ra.status], color: '#fff' }}>
                  {statusLabels[ra.status]}
                </Label>
                <span style={{ fontSize: 13 }}>{scopeModeLabels[ra.scope.mode]}</span>
                <span style={{ fontSize: 12, color: '#6a6e73' }}>
                  {t('cveDetail.riskAcceptanceCreatedBy', { name: ra.created_by_name })}
                </span>
                <Link to={scopedLink(`/risk-acceptances/${ra.id}`)} style={{ fontSize: 12 }}>
                  {t('cveDetail.viewRiskAcceptance')}
                </Link>
                {canEdit && (
                  <Link to={scopedLink(`/risk-acceptances/${ra.id}?edit=1`)} style={{ fontSize: 12 }}>
                    {t('cveDetail.editRiskAcceptance')}
                  </Link>
                )}
              </div>
              {ra.scope.mode !== 'all' && ra.scope.targets.length > 0 && (
                <ul style={{ listStyle: 'none', margin: '4px 0 0', padding: 0 }}>
                  {ra.scope.targets.map((target, j) => (
                    <li
                      key={j}
                      style={{ fontSize: 12, fontFamily: 'monospace', wordBreak: 'break-all', color: 'var(--pf-t--global--text--color--subtle)' }}
                    >
                      {targetLabel(target, deploymentNames)}
                    </li>
                  ))}
                </ul>
              )}
            </li>
          )
        })}
      </ul>
    </div>
  )
}
