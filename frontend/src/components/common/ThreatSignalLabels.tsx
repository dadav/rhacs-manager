import { Label, Tooltip } from '@patternfly/react-core'
import { useTranslation } from 'react-i18next'

/** true = flagged, false = not flagged, null/undefined = unknown (no scan data; never "safe"). */
type SignalValue = boolean | null | undefined
type SignalStatus = 'flagged' | 'notFlagged' | 'unknown'

interface ThreatSignalLabelsProps {
  isKev?: SignalValue
  knownRansomwareCampaign?: SignalValue
  /** Also show "not flagged" and "unknown" (CVE detail). Lists only show positive flags. */
  showStatus?: boolean
}

function signalStatus(value: SignalValue): SignalStatus {
  if (value === true) return 'flagged'
  if (value === false) return 'notFlagged'
  return 'unknown'
}

/** CISA KEV / known ransomware campaign labels (RHACS 5), shared by every CVE view. */
export function ThreatSignalLabels({ isKev, knownRansomwareCampaign, showStatus = false }: ThreatSignalLabelsProps) {
  const { t } = useTranslation()
  const signals = [
    { key: 'kev', status: signalStatus(isKev), color: 'red' as const },
    { key: 'ransomware', status: signalStatus(knownRansomwareCampaign), color: 'orangered' as const },
  ]
  const shown = showStatus ? signals : signals.filter(s => s.status === 'flagged')
  if (!shown.length) return null
  return (
    <span
      role="group"
      aria-label={t('threatSignals.label')}
      style={{ display: 'inline-flex', flexWrap: 'wrap', gap: 4, marginInlineStart: 6, verticalAlign: 'middle', fontFamily: 'var(--pf-t--global--font--family--body)' }}
    >
      {shown.map(s => (
        <Tooltip key={s.key} content={t(`threatSignals.${s.key}.tooltip.${s.status}`)}>
          <Label
            color={s.status === 'flagged' ? s.color : 'grey'}
            variant={s.status === 'unknown' ? 'outline' : 'filled'}
            isCompact
          >
            {showStatus ? t(`threatSignals.${s.key}.status.${s.status}`) : t(`threatSignals.${s.key}.short`)}
          </Label>
        </Tooltip>
      ))}
    </span>
  )
}
