import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import './ImpactAnalysisLoading.css'

const MESSAGES = [
  { atSeconds: 0, key: 'relevance' },
  { atSeconds: 6, key: 'components' },
  { atSeconds: 12, key: 'prerequisites' },
  { atSeconds: 18, key: 'impact' },
  { atSeconds: 24, key: 'measures' },
  { atSeconds: 30, key: 'nextSteps' },
  { atSeconds: 40, key: 'slow' },
  { atSeconds: 60, key: 'stillWaiting' },
] as const

const TYPE_INTERVAL_MS = 35
const FADE_OUT_MS = 400

const NODES = [
  { x: 18, y: 62, r: 3, duration: 2.6, delay: 0.2 },
  { x: 52, y: 26, r: 4, duration: 3.1, delay: 1.1 },
  { x: 70, y: 80, r: 3, duration: 2.4, delay: 0.7 },
  { x: 106, y: 48, r: 6, duration: 2.8, delay: 0 },
  { x: 140, y: 16, r: 3.5, duration: 3.4, delay: 1.6 },
  { x: 152, y: 82, r: 4, duration: 2.9, delay: 0.4 },
  { x: 186, y: 40, r: 5, duration: 2.5, delay: 1.3 },
  { x: 216, y: 74, r: 3, duration: 3.2, delay: 0.9 },
  { x: 228, y: 20, r: 2.5, duration: 2.7, delay: 2 },
]
const HUB_INDEX = 3

const LINKS: [number, number][] = [
  [0, 1], [0, 2], [1, 3], [2, 3], [1, 4], [3, 4], [3, 5], [2, 5], [4, 6], [5, 6], [6, 7], [6, 8], [5, 7],
]

const PULSES = [
  { from: 0, to: 1, duration: 2.8, delay: 0 },
  { from: 1, to: 3, duration: 2.2, delay: 0.6 },
  { from: 2, to: 3, duration: 2.6, delay: 2 },
  { from: 3, to: 5, duration: 3.1, delay: 1.1 },
  { from: 4, to: 6, duration: 2.5, delay: 0.3 },
  { from: 6, to: 7, duration: 3.4, delay: 1.6 },
  { from: 6, to: 8, duration: 2, delay: 0.9 },
]

function prefersMotion(): boolean {
  return typeof window.matchMedia === 'function'
    && window.matchMedia('(prefers-reduced-motion: no-preference)').matches
}

function showLoadingPanel(panel: HTMLDivElement | null) {
  panel?.scrollIntoView?.({ block: 'nearest', behavior: 'instant' })
}

function formatElapsed(totalSeconds: number): string {
  const minutes = Math.floor(totalSeconds / 60)
  const seconds = totalSeconds % 60
  return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`
}

function NetworkGraphic() {
  return (
    <svg className="impact-analysis-loading__network" viewBox="0 0 240 100" focusable="false">
      <g className="impact-analysis-loading__links">
        {LINKS.map(([from, to]) => (
          <line key={`${from}-${to}`} x1={NODES[from].x} y1={NODES[from].y} x2={NODES[to].x} y2={NODES[to].y} />
        ))}
      </g>
      <g>
        {PULSES.map(({ from, to, duration, delay }) => (
          <line
            key={`${from}-${to}`}
            className="impact-analysis-loading__pulse"
            pathLength={100}
            x1={NODES[from].x} y1={NODES[from].y} x2={NODES[to].x} y2={NODES[to].y}
            style={{ animationDuration: `${duration}s`, animationDelay: `-${delay}s` }}
          />
        ))}
      </g>
      <circle
        className="impact-analysis-loading__halo"
        cx={NODES[HUB_INDEX].x} cy={NODES[HUB_INDEX].y} r={NODES[HUB_INDEX].r}
      />
      <g>
        {NODES.map((node, index) => (
          <circle
            key={`${node.x}-${node.y}`}
            className={index === HUB_INDEX ? 'impact-analysis-loading__node is-hub' : 'impact-analysis-loading__node'}
            cx={node.x} cy={node.y} r={node.r}
            style={{ animationDuration: `${node.duration}s`, animationDelay: `-${node.delay}s` }}
          />
        ))}
      </g>
    </svg>
  )
}

function TypedLine({ text, animate, leaving }: { text: string; animate: boolean; leaving: boolean }) {
  const characters = Array.from(text)
  const total = characters.length
  const [typed, setTyped] = useState(0)
  const visible = animate ? Math.min(typed, total) : total
  const done = visible >= total

  useEffect(() => {
    if (done) return undefined
    const id = window.setInterval(() => setTyped(count => Math.min(count + 1, total)), TYPE_INTERVAL_MS)
    return () => window.clearInterval(id)
  }, [done, total])

  return (
    <p className={leaving ? 'impact-analysis-loading__message is-leaving' : 'impact-analysis-loading__message'}>
      <span className="impact-analysis-loading__typed">{characters.slice(0, visible).join('')}</span>
      {animate && <span className="impact-analysis-loading__cursor" />}
      <span className="impact-analysis-loading__rest">{characters.slice(visible).join('')}</span>
    </p>
  )
}

function MessageSequence({ cveId, deploymentName, animate }: { cveId: string; deploymentName: string; animate: boolean }) {
  const { t } = useTranslation()
  const [index, setIndex] = useState(0)
  const [leaving, setLeaving] = useState(false)

  useEffect(() => {
    const timers: number[] = []
    for (let next = 1; next < MESSAGES.length; next += 1) {
      const atMs = MESSAGES[next].atSeconds * 1000
      if (animate) timers.push(window.setTimeout(() => setLeaving(true), atMs - FADE_OUT_MS))
      timers.push(window.setTimeout(() => {
        setIndex(next)
        setLeaving(false)
      }, atMs))
    }
    return () => timers.forEach(id => window.clearTimeout(id))
  }, [animate])

  const text = t(`impactAnalysis.loading.messages.${MESSAGES[index].key}`, { cveId, deployment: deploymentName })
  return <TypedLine key={index} text={text} animate={animate} leaving={leaving} />
}

function ElapsedTime() {
  const { t } = useTranslation()
  const [seconds, setSeconds] = useState(0)

  useEffect(() => {
    const startedAt = Date.now()
    const id = window.setInterval(() => setSeconds(Math.floor((Date.now() - startedAt) / 1000)), 1000)
    return () => window.clearInterval(id)
  }, [])

  return <p className="impact-analysis-loading__elapsed">{t('impactAnalysis.loading.elapsed', { time: formatElapsed(seconds) })}</p>
}

interface Props {
  cveId: string
  deploymentName: string
}

export function ImpactAnalysisLoading({ cveId, deploymentName }: Props) {
  const [animate] = useState(prefersMotion)
  return (
    <div ref={showLoadingPanel} className="impact-analysis-loading" aria-hidden="true">
      <NetworkGraphic />
      <MessageSequence cveId={cveId} deploymentName={deploymentName} animate={animate} />
      <ElapsedTime />
    </div>
  )
}
