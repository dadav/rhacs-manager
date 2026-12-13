import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import { invalidateMyComments } from './comments'
import type { Paginated, CveListItem, CveDetail, AffectedDeployment, CveComment, CommentInput, ImageCveGroup, ImageCveDetail, FixRollupResponse } from '../types'
import { scopeApiParams, type ScopeParams } from '../hooks/useScope'

export const cveKeys = {
  list: (params: Record<string, unknown>) => ['cves', 'list', params] as const,
  // The scope is the last key element, so ['cves', 'detail', id] still matches every scope.
  detail: (id: string, scope: DetailScope = {}) => ['cves', 'detail', id, scope] as const,
  deployments: (id: string, scope: DetailScope = {}) => ['cves', 'deployments', id, scope] as const,
  comments: (id: string) => ['cves', 'comments', id] as const,
}

/** Sidebar scope sent with CVE detail requests; the backend only ever narrows visibility with it. */
type DetailScope = { cluster?: string; namespace?: string }

function detailScope(scope: ScopeParams): DetailScope {
  return { cluster: scope.cluster, namespace: scope.namespace }
}

interface CveListParams {
  page?: number
  page_size?: number
  search?: string
  severity?: number
  fixable?: boolean
  prioritized_only?: boolean
  subscribed_only?: boolean
  sort_by?: string
  sort_desc?: boolean
  cvss_min?: number
  epss_min?: number
  component?: string
  origin?: string
  risk_status?: string
  cluster?: string
  namespace?: string
  age_min?: number
  age_max?: number
  deployment?: string
  deployment_id?: string
  fix_overdue?: boolean
  remediation_status?: string
  show_suppressed?: boolean
  show_remediated?: boolean
  kev_only?: boolean
  ransomware_only?: boolean
}

function buildQuery(params: CveListParams): string {
  const q = new URLSearchParams()
  Object.entries(params).forEach(([k, v]) => {
    if (v === undefined || v === null || v === '') return
    if (Array.isArray(v)) {
      v.forEach(item => q.append(k, String(item)))
    } else {
      q.set(k, String(v))
    }
  })
  const s = q.toString()
  return s ? `?${s}` : ''
}

function sameListScope(previousKey: readonly unknown[] | undefined, scope: ScopeParams) {
  const previous = previousKey?.[2] as ReturnType<typeof scopeApiParams> | undefined
  return previous?.cluster === scope.cluster && previous?.namespace === scope.namespace &&
    Boolean(previous?.ignore_thresholds) === Boolean(scope.ignoreThresholds)
}

export function useCves(params: CveListParams = {}, scope: ScopeParams = {}, enabled = true) {
  const merged = { ...params, ...scopeApiParams(scope) }
  return useQuery({
    queryKey: cveKeys.list(merged as Record<string, unknown>),
    queryFn: ({ signal }) => api.get<Paginated<CveListItem>>(`/cves${buildQuery(merged)}`, { signal }),
    enabled,
    placeholderData: (data, previous) => sameListScope(previous?.queryKey, scope) ? data : undefined,
  })
}

export function useCveDetail(cveId: string, scope: ScopeParams = {}) {
  const params = detailScope(scope)
  return useQuery({
    queryKey: cveKeys.detail(cveId, params),
    queryFn: ({ signal }) => api.get<CveDetail>(`/cves/${encodeURIComponent(cveId)}${buildQuery(params)}`, { signal }),
    enabled: !!cveId,
  })
}

export function useCveDeployments(cveId: string, scope: ScopeParams = {}) {
  const params = detailScope(scope)
  return useQuery({
    queryKey: cveKeys.deployments(cveId, params),
    queryFn: ({ signal }) =>
      api.get<AffectedDeployment[]>(`/cves/${encodeURIComponent(cveId)}/deployments${buildQuery(params)}`, { signal }),
    enabled: !!cveId,
  })
}

export function useCveComments(cveId: string) {
  return useQuery({
    queryKey: cveKeys.comments(cveId),
    queryFn: () => api.get<CveComment[]>(`/cves/${encodeURIComponent(cveId)}/comments`),
    enabled: !!cveId,
    refetchInterval: 30000,
  })
}

interface ImageFilterParams {
  search?: string
  severity?: number
  fixable?: boolean
  cvss_min?: number
  epss_min?: number
  component?: string
  origin?: string
  image_name?: string
  kev_only?: boolean
  ransomware_only?: boolean
}

export function useCvesByImage(scope: ScopeParams = {}, filters: ImageFilterParams = {}, enabled = true) {
  const merged = { ...filters, ...scopeApiParams(scope) }
  return useQuery({
    queryKey: ['cves', 'by-image', merged],
    queryFn: ({ signal }) => api.get<ImageCveGroup[]>(`/cves/by-image${buildQuery(merged)}`, { signal }),
    enabled,
    placeholderData: (data, previous) => sameListScope(previous?.queryKey, scope) ? data : undefined,
  })
}

export function useCvesForImage(imageId: string, scope: ScopeParams = {}, filters: Record<string, string | number | boolean | undefined> = {}) {
  return useQuery({
    queryKey: ['cves', 'by-image', imageId, scope, filters],
    queryFn: ({ signal }) => {
      const q = new URLSearchParams()
      if (scope.cluster) q.set('cluster', scope.cluster)
      if (scope.namespace) q.set('namespace', scope.namespace)
      if (scope.ignoreThresholds) q.set('ignore_thresholds', 'true')
      for (const [k, v] of Object.entries(filters)) {
        if (v !== undefined && v !== '') q.set(k, String(v))
      }
      const s = q.toString()
      return api.get<ImageCveDetail[]>(`/cves/by-image/${encodeURIComponent(imageId)}/cves${s ? `?${s}` : ''}`, { signal })
    },
    enabled: !!imageId,
  })
}

export interface CveFixesParams extends CveListParams {
  fixable_only?: boolean
  image_id?: string
}

/**
 * Component roll-up (GET /cves/fixes). Takes the same filters as useCves so all
 * views show the same CVE set. `enabled` lets callers skip the request until the
 * view is visible; the org-wide roll-up is expensive for sec-team users.
 */
export function useCveFixes(params: CveFixesParams, scope: ScopeParams = {}, enabled = true) {
  const merged = { ...params, ...scopeApiParams(scope) }
  return useQuery({
    queryKey: ['cves', 'fixes', merged],
    queryFn: ({ signal }) => api.get<FixRollupResponse>(`/cves/fixes${buildQuery(merged)}`, { signal }),
    enabled,
    placeholderData: (data, previous) => sameListScope(previous?.queryKey, scope) ? data : undefined,
  })
}

export function useAddCveComment(cveId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (payload: CommentInput) =>
      api.post<CveComment>(`/cves/${encodeURIComponent(cveId)}/comments`, payload),
    onSuccess: () =>
      Promise.all([qc.invalidateQueries({ queryKey: cveKeys.comments(cveId) }), invalidateMyComments(qc)]),
  })
}

export function useEditCveComment(cveId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ commentId, payload }: { commentId: string; payload: CommentInput }) =>
      api.patch<CveComment>(`/cves/${encodeURIComponent(cveId)}/comments/${commentId}`, payload),
    onSuccess: () =>
      Promise.all([qc.invalidateQueries({ queryKey: cveKeys.comments(cveId) }), invalidateMyComments(qc)]),
  })
}

export function useDeleteCveComment(cveId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (commentId: string) =>
      api.delete(`/cves/${encodeURIComponent(cveId)}/comments/${commentId}`),
    onSuccess: () =>
      Promise.all([qc.invalidateQueries({ queryKey: cveKeys.comments(cveId) }), invalidateMyComments(qc)]),
  })
}
