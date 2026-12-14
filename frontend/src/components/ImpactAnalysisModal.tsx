import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import {
  Alert, Button, DescriptionList, DescriptionListDescription, DescriptionListGroup, DescriptionListTerm,
  ExpandableSection, Flex, Modal, ModalBody, ModalFooter, ModalHeader, ProgressStep, ProgressStepper,
  Skeleton, Stack, Title,
} from '@patternfly/react-core'
import { Table, Tbody, Td, Th, Thead, Tr } from '@patternfly/react-table'
import { runImpactAnalysis, useImpactAnalysisPreview, type ImpactScope } from '../api/impactAnalysis'
import type { AffectedDeployment, ImpactAnalysisPreview, ImpactAnalysisResult, ImpactAnalysisSections } from '../types'
import { getErrorMessage } from '../utils/errors'
import { formatCvss, formatEpssPercent } from '../utils/format'
import { SeverityBadge } from './common/SeverityBadge'
import { ThreatSignalLabels } from './common/ThreatSignalLabels'
import { ImpactAnalysisLoading } from './ImpactAnalysisLoading'
import './ImpactAnalysisModal.css'

type RunState =
  | { status: 'idle' }
  | { status: 'running' }
  | { status: 'done'; result: ImpactAnalysisResult }
  | { status: 'failed'; error: unknown }
  | { status: 'cancelled' }

type StepState = 'done' | 'running' | 'waiting' | 'pending' | 'failed' | 'cancelled'

const STEP_VARIANT: Record<StepState, 'success' | 'info' | 'pending' | 'default' | 'danger' | 'warning'> = {
  done: 'success',
  running: 'info',
  waiting: 'pending',
  pending: 'default',
  failed: 'danger',
  cancelled: 'warning',
}

interface Props {
  cveId: string
  deployment: AffectedDeployment
  scope: ImpactScope
  onClose: () => void
}

/** Step states derived only from real request states; no timers or percentages. */
function stepStates(previewStatus: 'pending' | 'error' | 'success', run: RunState): StepState[] {
  const findings: StepState = previewStatus === 'pending' ? 'running' : previewStatus === 'error' ? 'failed' : 'done'
  let analysis: StepState = 'pending'
  if (findings === 'done') {
    analysis = {
      idle: 'waiting', running: 'running', done: 'done', failed: 'failed', cancelled: 'cancelled',
    }[run.status] as StepState
  }
  const result: StepState = run.status === 'done' ? 'done' : 'pending'
  return ['done', findings, analysis, result]
}

function sectionText(title: string, items: string[], empty: string): string {
  return [title, ...(items.length ? items.map(item => `- ${item}`) : [`- ${empty}`])].join('\n')
}

/** Plain-text export of facts and AI text for the clipboard. */
export function resultAsText(result: ImpactAnalysisResult, t: TFunction): string {
  const facts = result.findings.map(f => {
    const image = result.images.find(i => i.label === f.image_label)
    const fix = f.fixed_by ?? t('impactAnalysis.facts.notFixable')
    return `- ${f.image_label} (${image?.image_name ?? ''}): ${f.component_name ?? ''} ${f.component_version ?? ''}, ${t('impactAnalysis.facts.fixedBy')}: ${fix}`
  })
  const a = result.analysis
  const empty = t('impactAnalysis.ai.empty')
  return [
    `${result.cve_id} / ${result.cluster_name} / ${result.namespace} / ${result.deployment_name}`,
    '',
    t('impactAnalysis.facts.title'),
    ...facts,
    '',
    t('impactAnalysis.ai.title'),
    t('impactAnalysis.ai.disclaimer'),
    '',
    t('impactAnalysis.ai.summary'),
    a.summary,
    '',
    sectionText(t('impactAnalysis.ai.impacts'), a.impacts, empty),
    '',
    sectionText(t('impactAnalysis.ai.prerequisites'), a.prerequisites, empty),
    '',
    sectionText(t('impactAnalysis.ai.recommendations'), a.recommendations, empty),
    '',
    sectionText(t('impactAnalysis.ai.openQuestions'), a.open_questions, empty),
  ].join('\n')
}

function FactsSection({ preview }: { preview: ImpactAnalysisPreview }) {
  const { t } = useTranslation()
  return (
    <section aria-labelledby="impact-facts-title">
      <Title headingLevel="h3" size="md" id="impact-facts-title">{t('impactAnalysis.facts.title')}</Title>
      <p className="impact-analysis-hint">{t('impactAnalysis.facts.hint')}</p>
      <Flex spaceItems={{ default: 'spaceItemsSm' }} alignItems={{ default: 'alignItemsCenter' }} className="impact-analysis-scores">
        <SeverityBadge severity={preview.severity} />
        <span>{t('impactAnalysis.facts.cvss')}: {formatCvss(preview.cvss)}</span>
        <span>{t('impactAnalysis.facts.epss')}: {formatEpssPercent(preview.epss_probability)}</span>
        <ThreatSignalLabels isKev={preview.is_kev} />
      </Flex>
      <Table variant="compact" aria-label={t('impactAnalysis.facts.imagesTable')}>
        <Thead>
          <Tr>
            <Th width={15}>{t('impactAnalysis.facts.label')}</Th>
            <Th>{t('impactAnalysis.facts.image')}</Th>
          </Tr>
        </Thead>
        <Tbody>
          {preview.images.map(image => (
            <Tr key={image.label}>
              <Td dataLabel={t('impactAnalysis.facts.label')}><strong>{image.label}</strong></Td>
              <Td dataLabel={t('impactAnalysis.facts.image')} className="impact-analysis-mono">{image.image_name}</Td>
            </Tr>
          ))}
        </Tbody>
      </Table>
      <Table variant="compact" aria-label={t('impactAnalysis.facts.componentsTable')}>
        <Thead>
          <Tr>
            <Th width={15}>{t('impactAnalysis.facts.label')}</Th>
            <Th>{t('impactAnalysis.facts.component')}</Th>
            <Th>{t('impactAnalysis.facts.version')}</Th>
            <Th>{t('impactAnalysis.facts.fixedBy')}</Th>
          </Tr>
        </Thead>
        <Tbody>
          {preview.findings.map((f, index) => (
            <Tr key={`${f.image_label}-${f.component_name}-${f.component_version}-${index}`}>
              <Td dataLabel={t('impactAnalysis.facts.label')}>{f.image_label}</Td>
              <Td dataLabel={t('impactAnalysis.facts.component')} className="impact-analysis-mono">{f.component_name ?? '–'}</Td>
              <Td dataLabel={t('impactAnalysis.facts.version')} className="impact-analysis-mono">{f.component_version ?? '–'}</Td>
              <Td dataLabel={t('impactAnalysis.facts.fixedBy')} className="impact-analysis-mono">
                {f.fixed_by ?? t('impactAnalysis.facts.notFixable')}
              </Td>
            </Tr>
          ))}
        </Tbody>
      </Table>
    </section>
  )
}

function TransmittedSection({ preview }: { preview: ImpactAnalysisPreview }) {
  const { t } = useTranslation()
  const [expanded, setExpanded] = useState(false)
  return (
    <ExpandableSection
      toggleText={t('impactAnalysis.transmitted.toggle')}
      isExpanded={expanded}
      onToggle={(_event, value) => setExpanded(value)}
    >
      <p className="impact-analysis-hint">{t('impactAnalysis.transmitted.hint')}</p>
      <p className="impact-analysis-hint">
        {t('impactAnalysis.transmitted.size', { size: preview.context_chars, limit: preview.max_context_chars })}
      </p>
      <pre
        className="impact-analysis-json"
        role="region"
        aria-label={t('impactAnalysis.transmitted.json')}
        // Scrollable block: focusable so keyboard users can scroll it.
        // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
        tabIndex={0}
      >
        {JSON.stringify(preview.transmitted, null, 2)}
      </pre>
    </ExpandableSection>
  )
}

function AiList({ title, items }: { title: string; items: string[] }) {
  const { t } = useTranslation()
  return (
    <div>
      <Title headingLevel="h4" size="md">{title}</Title>
      {items.length ? (
        <ul className="impact-analysis-list">
          {items.map((item, index) => <li key={index}>{item}</li>)}
        </ul>
      ) : <p className="impact-analysis-hint">{t('impactAnalysis.ai.empty')}</p>}
    </div>
  )
}

function AiSection({ analysis, durationMs, headingRef }: {
  analysis: ImpactAnalysisSections
  durationMs: number
  headingRef: React.RefObject<HTMLHeadingElement | null>
}) {
  const { t } = useTranslation()
  // All AI text is rendered as React text nodes; it never becomes HTML or markup.
  return (
    <section aria-labelledby="impact-ai-title">
      <Title headingLevel="h3" size="md" id="impact-ai-title" className="impact-analysis-ai-title" ref={headingRef} tabIndex={-1}>
        {t('impactAnalysis.ai.title')}
      </Title>
      <Stack hasGutter>
        <div>
          <Title headingLevel="h4" size="md">{t('impactAnalysis.ai.summary')}</Title>
          <p className="impact-analysis-text">{analysis.summary}</p>
        </div>
        <AiList title={t('impactAnalysis.ai.impacts')} items={analysis.impacts} />
        <AiList title={t('impactAnalysis.ai.prerequisites')} items={analysis.prerequisites} />
        <AiList title={t('impactAnalysis.ai.recommendations')} items={analysis.recommendations} />
        <AiList title={t('impactAnalysis.ai.openQuestions')} items={analysis.open_questions} />
        <p className="impact-analysis-hint">{t('impactAnalysis.ai.duration', { seconds: (durationMs / 1000).toFixed(1) })}</p>
      </Stack>
    </section>
  )
}

export function ImpactAnalysisModal({ cveId, deployment, scope, onClose }: Props) {
  const { t } = useTranslation()
  const titleId = useId()
  const preview = useImpactAnalysisPreview(cveId, deployment.deployment_id, scope)
  const [run, setRun] = useState<RunState>({ status: 'idle' })
  const [copyStatus, setCopyStatus] = useState<'idle' | 'copied' | 'failed'>('idle')
  const controllerRef = useRef<AbortController | null>(null)
  // Incremented on every start, cancel and unmount; a response is applied only for the current id.
  const requestIdRef = useRef(0)
  const resultHeadingRef = useRef<HTMLHeadingElement | null>(null)

  const abortCurrent = useCallback(() => {
    requestIdRef.current += 1
    controllerRef.current?.abort()
    controllerRef.current = null
  }, [])

  useEffect(() => abortCurrent, [abortCurrent])

  useEffect(() => {
    if (run.status !== 'done') return
    const heading = resultHeadingRef.current
    heading?.focus({ preventScroll: true })
    heading?.scrollIntoView?.({ block: 'nearest', behavior: 'instant' })
  }, [run.status])

  const start = useCallback(() => {
    abortCurrent()
    const requestId = requestIdRef.current
    const controller = new AbortController()
    controllerRef.current = controller
    setCopyStatus('idle')
    setRun({ status: 'running' })
    runImpactAnalysis(cveId, deployment.deployment_id, scope, controller.signal).then(
      result => {
        if (requestIdRef.current !== requestId) return
        controllerRef.current = null
        setRun({ status: 'done', result })
      },
      error => {
        if (requestIdRef.current !== requestId) return
        controllerRef.current = null
        setRun({ status: 'failed', error })
      },
    )
  }, [abortCurrent, cveId, deployment.deployment_id, scope])

  const cancel = useCallback(() => {
    abortCurrent()
    setRun({ status: 'cancelled' })
  }, [abortCurrent])

  const close = useCallback(() => {
    abortCurrent()
    onClose()
  }, [abortCurrent, onClose])

  const copy = useCallback(async () => {
    if (run.status !== 'done') return
    try {
      await navigator.clipboard.writeText(resultAsText(run.result, t))
      setCopyStatus('copied')
    } catch {
      setCopyStatus('failed')
    }
  }, [run, t])

  const steps = stepStates(preview.status, run)
  const stepTitles = [
    t('impactAnalysis.steps.selected'),
    t('impactAnalysis.steps.findings'),
    t('impactAnalysis.steps.analysis'),
    t('impactAnalysis.steps.result'),
  ]
  const currentStep = steps.findIndex(state => state === 'running' || state === 'waiting')

  let statusMessage = t('impactAnalysis.status.loadingFindings')
  if (preview.isError) statusMessage = t('impactAnalysis.status.previewFailed')
  else if (preview.isSuccess) {
    statusMessage = {
      idle: t('impactAnalysis.status.ready'),
      running: t('impactAnalysis.status.running'),
      done: t('impactAnalysis.status.done'),
      failed: t('impactAnalysis.status.failed'),
      cancelled: t('impactAnalysis.status.cancelled'),
    }[run.status]
  }

  if (run.status === 'done' && copyStatus === 'copied') statusMessage = t('impactAnalysis.actions.copied')

  const facts = run.status === 'done' ? run.result : preview.data

  return (
    <Modal isOpen variant="large" onClose={close} aria-labelledby={titleId}>
      <ModalHeader title={t('impactAnalysis.title')} labelId={titleId} description={t('impactAnalysis.description')} />
      <ModalBody>
        <Stack hasGutter>
          <DescriptionList isHorizontal isCompact columnModifier={{ default: '1Col', md: '2Col' }}>
            <DescriptionListGroup>
              <DescriptionListTerm>{t('impactAnalysis.context.cve')}</DescriptionListTerm>
              <DescriptionListDescription className="impact-analysis-mono">{cveId}</DescriptionListDescription>
            </DescriptionListGroup>
            <DescriptionListGroup>
              <DescriptionListTerm>{t('impactAnalysis.context.deployment')}</DescriptionListTerm>
              <DescriptionListDescription className="impact-analysis-mono">{deployment.deployment_name}</DescriptionListDescription>
            </DescriptionListGroup>
            <DescriptionListGroup>
              <DescriptionListTerm>{t('impactAnalysis.context.cluster')}</DescriptionListTerm>
              <DescriptionListDescription>{deployment.cluster_name}</DescriptionListDescription>
            </DescriptionListGroup>
            <DescriptionListGroup>
              <DescriptionListTerm>{t('impactAnalysis.context.namespace')}</DescriptionListTerm>
              <DescriptionListDescription>{deployment.namespace}</DescriptionListDescription>
            </DescriptionListGroup>
          </DescriptionList>

          <ProgressStepper aria-label={t('impactAnalysis.steps.label')} isCompact={false}>
            {steps.map((state, index) => (
              <ProgressStep
                key={index}
                id={`impact-step-${index}`}
                titleId={`impact-step-${index}-title`}
                variant={STEP_VARIANT[state]}
                isCurrent={index === currentStep}
                description={t(`impactAnalysis.stepState.${state}`)}
                aria-label={`${stepTitles[index]}: ${t(`impactAnalysis.stepState.${state}`)}`}
              >
                {stepTitles[index]}
              </ProgressStep>
            ))}
          </ProgressStepper>

          <div role="status" aria-live="polite" className="pf-v6-screen-reader">{statusMessage}</div>

          {preview.isPending && (
            <div aria-hidden="true">
              <Skeleton width="60%" screenreaderText={t('impactAnalysis.status.loadingFindings')} />
              <Skeleton width="90%" />
              <Skeleton width="75%" />
            </div>
          )}
          {preview.isError && (
            <Alert isInline variant="danger" title={t('impactAnalysis.previewErrorTitle')}>
              {getErrorMessage(preview.error)}
            </Alert>
          )}

          {facts && <FactsSection preview={facts} />}

          {run.status === 'running' && (
            <ImpactAnalysisLoading cveId={cveId} deploymentName={deployment.deployment_name} />
          )}
          {run.status === 'done' && (
            <Stack hasGutter className="impact-analysis-result">
              <Alert isInline variant="warning" title={t('impactAnalysis.ai.disclaimerTitle')}>
                {t('impactAnalysis.ai.disclaimer')}
              </Alert>
              <AiSection analysis={run.result.analysis} durationMs={run.result.duration_ms} headingRef={resultHeadingRef} />
            </Stack>
          )}
          {run.status === 'failed' && (
            <Alert isInline variant="danger" title={t('impactAnalysis.errorTitle')}>
              {getErrorMessage(run.error)}
            </Alert>
          )}
          {run.status === 'cancelled' && (
            <Alert isInline variant="warning" title={t('impactAnalysis.cancelled')} />
          )}
          {preview.data && run.status !== 'done' && <TransmittedSection preview={preview.data} />}
          {preview.data && (
            <Alert isInline isPlain variant="info" title={t('impactAnalysis.retention')} />
          )}
        </Stack>
      </ModalBody>
      <ModalFooter>
        {run.status === 'idle' && (
          <Button variant="primary" onClick={start} isDisabled={!preview.isSuccess}>
            {t('impactAnalysis.actions.send')}
          </Button>
        )}
        {run.status === 'running' && (
          <Button variant="secondary" onClick={cancel}>{t('impactAnalysis.actions.cancel')}</Button>
        )}
        {(run.status === 'done' || run.status === 'failed' || run.status === 'cancelled') && (
          <Button variant={run.status === 'done' ? 'secondary' : 'primary'} onClick={start} isDisabled={!preview.isSuccess}>
            {t('impactAnalysis.actions.retry')}
          </Button>
        )}
        {run.status === 'done' && (
          <Button variant="secondary" onClick={copy}>
            {copyStatus === 'copied' ? t('impactAnalysis.actions.copied') : t('impactAnalysis.actions.copy')}
          </Button>
        )}
        <Button variant="link" onClick={close}>{t('common.close')}</Button>
        {copyStatus === 'failed' && (
          <span role="alert" className="impact-analysis-copy-error">{t('impactAnalysis.actions.copyFailed')}</span>
        )}
      </ModalFooter>
    </Modal>
  )
}
