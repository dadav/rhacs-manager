import { CveAliasBadges } from '../common/CveAliasBadges'
import { ThreatSignalLabels } from '../common/ThreatSignalLabels'
import {
  CartesianGrid,
  ReferenceArea,
  ReferenceLine,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
  ZAxis,
} from 'recharts'
import { Link } from 'react-router'
import { useTranslation } from 'react-i18next'
import { formatCvss, formatEpssPercent } from '../../utils/format'
import { CHART_SEVERITY_COLORS, STAT_TEXT_COLORS } from '../../tokens'
import { Severity } from '../../types'
import type { EpssMatrixPoint } from '../../types'
import { ChartLegend } from './ChartLegend'

// Zone boundaries. The drilldown links rely on the CVE list's inclusive
// `cvss_min` / `epss_min` filters, so a point on a boundary belongs to the
// upper zone here as well.
export const EPSS_ZONE_THRESHOLD = 0.1
export const CVSS_ZONE_THRESHOLD = 7

// EPSS piles up near 0; a square-root axis gives the low range room while
// keeping 0 and 100 % at the ends. Ticks include the zone threshold.
const EPSS_TICKS = [0, 0.01, EPSS_ZONE_THRESHOLD, 0.25, 0.5, 1]
const CVSS_TICKS = [0, 2, 4, CVSS_ZONE_THRESHOLD, 10]

const SEVERITY_ORDER = [Severity.CRITICAL, Severity.IMPORTANT, Severity.MODERATE, Severity.LOW, Severity.UNKNOWN]

const AXIS_COLOR = 'var(--pf-t--global--text--color--subtle, #8a8d90)'
const GRID_COLOR = 'var(--pf-t--global--border--color--default, #444548)'
const LABEL_HALO = { stroke: 'var(--pf-t--global--background--color--primary--default, #fff)', strokeWidth: 3 }

interface Props {
  data: EpssMatrixPoint[]
  onDotClick?: (cveId: string) => void
  // CVE list targets for the keyboard path to the plotted CVEs. The caller
  // builds them so the sidebar scope and threshold opt-out carry over.
  criticalZoneHref?: string
  allCvesHref?: string
}

interface TooltipPayload {
  payload?: EpssMatrixPoint
}

export function EpssMatrixTooltip({ active, payload }: { active?: boolean; payload?: TooltipPayload[] }) {
  const { t } = useTranslation()
  if (!active || !payload?.[0]?.payload) return null
  const d = payload[0].payload
  return (
    <div style={{
      background: 'var(--pf-t--global--background--color--primary--default, #1b1d21)',
      border: '1px solid var(--pf-t--global--border--color--default, #4f5255)',
      color: 'var(--pf-t--global--text--color--regular, #e8e8e8)',
      padding: '8px 12px',
      borderRadius: 4,
      fontSize: 12,
    }}>
      <strong>{d.cve_id}<CveAliasBadges aliases={d.aliases} /></strong>
      <ThreatSignalLabels isKev={d.is_kev} knownRansomwareCampaign={d.known_ransomware_campaign} />
      <div>CVSS: {formatCvss(d.cvss)}</div>
      <div>EPSS: {formatEpssPercent(d.epss)}</div>
      <div>{d.fixable ? t('dashboard.fixable') : t('dashboard.unfixable')}</div>
    </div>
  )
}

export function isCriticalZone(point: Pick<EpssMatrixPoint, 'cvss' | 'epss'>): boolean {
  return point.cvss >= CVSS_ZONE_THRESHOLD && point.epss >= EPSS_ZONE_THRESHOLD
}

export function EpssRiskMatrix({ data, onDotClick, criticalZoneHref, allCvesHref }: Props) {
  const { t } = useTranslation()

  // Only the critical zone is tinted: the dots already carry severity color,
  // and large tinted fields hid same-hued dots (gold on gold, blue on blue).
  // The other zones are named by their label color: severity orange for high
  // CVSS, EPSS gold for high likelihood (DESIGN.md "Gold Is Not Orange").
  const zones = [
    { x1: 0, x2: EPSS_ZONE_THRESHOLD, y1: 0, y2: CVSS_ZONE_THRESHOLD, label: t('epssMatrix.lowRisk'), labelColor: AXIS_COLOR },
    { x1: 0, x2: EPSS_ZONE_THRESHOLD, y1: CVSS_ZONE_THRESHOLD, y2: 10, label: t('epssMatrix.severe'), labelColor: STAT_TEXT_COLORS.warning },
    { x1: EPSS_ZONE_THRESHOLD, x2: 1, y1: 0, y2: CVSS_ZONE_THRESHOLD, label: t('epssMatrix.highLikelihood'), labelColor: STAT_TEXT_COLORS.epss },
    { x1: EPSS_ZONE_THRESHOLD, x2: 1, y1: CVSS_ZONE_THRESHOLD, y2: 10, label: t('epssMatrix.criticalRisk'), labelColor: STAT_TEXT_COLORS.danger, fill: CHART_SEVERITY_COLORS[4] },
  ]

  const bySeverity = data.reduce<Record<number, EpssMatrixPoint[]>>((acc, p) => {
    if (!acc[p.severity]) acc[p.severity] = []
    acc[p.severity].push(p)
    return acc
  }, {})

  const criticalCount = data.filter(isCriticalZone).length

  const legendItems = SEVERITY_ORDER
    .filter(sev => bySeverity[sev]?.length)
    .map(sev => ({
      key: String(sev),
      label: t(`severity.${sev}`),
      color: CHART_SEVERITY_COLORS[sev],
      count: bySeverity[sev].length,
    }))

  return (
    <div>
      <ChartLegend items={legendItems} ariaLabel={t('epssMatrix.legend')} placement="top" />
      <div role="img" aria-label={`${t('dashboard.epssMatrix')}: ${t('dashboard.epssMatrixDescription')}`}>
        <ResponsiveContainer width="100%" height={300}>
          <ScatterChart accessibilityLayer={false} margin={{ top: 12, right: 16, bottom: 20, left: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke={GRID_COLOR} />
            <XAxis
              type="number"
              dataKey="epss"
              name="EPSS"
              scale="sqrt"
              domain={[0, 1]}
              ticks={EPSS_TICKS}
              interval={0}
              tickFormatter={v => `${Math.round(v * 100)}%`}
              tick={{ fill: AXIS_COLOR, fontSize: 11 }}
              label={{ value: 'EPSS', position: 'insideBottom', offset: -12, fontSize: 11, fill: AXIS_COLOR }}
            />
            <YAxis
              type="number"
              dataKey="cvss"
              name="CVSS"
              domain={[0, 10]}
              ticks={CVSS_TICKS}
              interval={0}
              width={44}
              tick={{ fill: AXIS_COLOR, fontSize: 11 }}
              label={{ value: 'CVSS', angle: -90, position: 'insideLeft', offset: 8, fontSize: 11, fill: AXIS_COLOR }}
            />
            <ZAxis range={[36, 36]} />
            <Tooltip content={<EpssMatrixTooltip />} />
            {zones.map(z => (
              <ReferenceArea
                key={z.label}
                x1={z.x1} x2={z.x2} y1={z.y1} y2={z.y2}
                fill={z.fill ?? 'none'}
                fillOpacity={z.fill ? 0.08 : 0}
                label={{ value: z.label, fontSize: 11, fontWeight: 600, fill: z.labelColor, position: 'insideTopRight', halo: LABEL_HALO }}
              />
            ))}
            <ReferenceLine x={EPSS_ZONE_THRESHOLD} stroke={STAT_TEXT_COLORS.epss} strokeDasharray="4 4" />
            <ReferenceLine y={CVSS_ZONE_THRESHOLD} stroke={STAT_TEXT_COLORS.warning} strokeDasharray="4 4" />
            {SEVERITY_ORDER.slice().reverse().filter(sev => bySeverity[sev]).map(sev => (
              <Scatter
                key={sev}
                data={bySeverity[sev]}
                fill={CHART_SEVERITY_COLORS[sev]}
                fillOpacity={0.75}
                // Thousands of points: an entry animation re-renders every dot per
                // frame and blocks the main thread long enough to stall the other charts.
                isAnimationActive={false}
                style={onDotClick ? { cursor: 'pointer' } : undefined}
                onClick={onDotClick ? (point) => {
                  onDotClick((point as unknown as EpssMatrixPoint).cve_id)
                } : undefined}
              />
            ))}
          </ScatterChart>
        </ResponsiveContainer>
      </div>
      {(criticalZoneHref || allCvesHref) && (
        <ul className="chart-links" aria-label={t('epssMatrix.cveLinks')}>
          {criticalZoneHref && criticalCount > 0 && (
            <li>
              <Link to={criticalZoneHref}>
                {t('epssMatrix.showCriticalZone')}
              </Link>
            </li>
          )}
          {allCvesHref && (
            <li>
              <Link to={allCvesHref}>{t('epssMatrix.showAllByEpss')}</Link>
            </li>
          )}
        </ul>
      )}
    </div>
  )
}
