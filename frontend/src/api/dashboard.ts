import { useQuery } from '@tanstack/react-query'
import { api } from './client'
import type { DashboardData } from '../types'
import type { ScopeParams } from '../hooks/useScope'

export const dashboardKeys = {
  main: (scope: ScopeParams = {}) => ['dashboard', 'main', scope] as const,
}

function scopeQuery(scope: ScopeParams): string {
  const q = new URLSearchParams()
  if (scope.cluster) q.set('cluster', scope.cluster)
  if (scope.namespace) q.set('namespace', scope.namespace)
  if (scope.ignoreThresholds) q.set('ignore_thresholds', 'true')
  const s = q.toString()
  return s ? `?${s}` : ''
}

export function useDashboard(scope: ScopeParams = {}) {
  return useQuery({
    queryKey: dashboardKeys.main(scope),
    queryFn: ({ signal }) => api.get<DashboardData>(`/dashboard${scopeQuery(scope)}`, { signal }),
    refetchInterval: 5 * 60 * 1000,
  })
}
