import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ResponsibilityRule, ResponsibilityWorkload } from '../types'
import { api } from './client'
import { invalidateCveViews } from './invalidate'

const path = '/responsibility-rules'
const queryKey = ['responsibility-rules']

export function useRules() {
  return useQuery({ queryKey, queryFn: () => api.get<ResponsibilityRule[]>(path) })
}

export function useInventory(search: string) {
  return useQuery({
    queryKey: [...queryKey, 'inventory', search],
    queryFn: () => api.get<ResponsibilityWorkload[]>(`${path}/inventory?q=${encodeURIComponent(search)}`),
  })
}

type Change = { action: 'delete'; rule: ResponsibilityRule } | {
  action: 'save'; workload: ResponsibilityWorkload; rule?: ResponsibilityRule; repositories: string[]
}

export function useChangeRule() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (change: Change) => {
      const { rule } = change
      if (change.action === 'delete') {
        return api.delete(`${path}/${change.rule.id}?version=${change.rule.version}`)
      }
      const { repositories, workload: { cluster_name, namespace, deployment_id } } = change
      if (rule) await api.put(`${path}/${rule.id}`, { version: rule.version, repositories })
      else await api.post(path, { cluster_name, namespace, deployment_id, repositories })
    },
    onSettled: async () => {
      await Promise.all([client.invalidateQueries({ queryKey }), invalidateCveViews(client),
        client.invalidateQueries({ queryKey: ['remediations'] }), client.invalidateQueries({ queryKey: ['escalations'] })])
    },
  })
}
