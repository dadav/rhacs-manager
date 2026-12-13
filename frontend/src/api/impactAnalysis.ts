import { useQuery } from '@tanstack/react-query'
import { api } from './client'
import type { ImpactAnalysisPreview, ImpactAnalysisResult } from '../types'

/** Sidebar scope of the CVE detail view; the backend only ever narrows visibility with it. */
export interface ImpactScope {
  cluster?: string
  namespace?: string
}

function scopeQuery(scope: ImpactScope, extra: Record<string, string> = {}): string {
  const q = new URLSearchParams(extra)
  if (scope.cluster) q.set('cluster', scope.cluster)
  if (scope.namespace) q.set('namespace', scope.namespace)
  const s = q.toString()
  return s ? `?${s}` : ''
}

function basePath(cveId: string): string {
  return `/cves/${encodeURIComponent(cveId)}/impact-analysis`
}

/** Exactly the data a confirmed analysis would send. Never calls Lightspeed. */
export function useImpactAnalysisPreview(cveId: string, deploymentId: string, scope: ImpactScope) {
  return useQuery({
    queryKey: ['cves', 'impact-analysis-preview', cveId, deploymentId, scope.cluster ?? '', scope.namespace ?? ''],
    queryFn: ({ signal }) =>
      api.get<ImpactAnalysisPreview>(
        `${basePath(cveId)}/preview${scopeQuery(scope, { deployment_id: deploymentId })}`,
        { signal },
      ),
    // Each modal opening rechecks the current findings; a stale preview must not be shown.
    staleTime: 0,
    gcTime: 0,
    retry: false,
  })
}

/** One Lightspeed analysis. Results are never cached or persisted. */
export function runImpactAnalysis(
  cveId: string,
  deploymentId: string,
  scope: ImpactScope,
  signal: AbortSignal,
): Promise<ImpactAnalysisResult> {
  return api.post<ImpactAnalysisResult>(
    `${basePath(cveId)}${scopeQuery(scope)}`,
    { deployment_id: deploymentId },
    { signal },
  )
}
