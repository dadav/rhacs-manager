export interface DeploymentTarget {
  namespace: string
  cluster_name: string
  responsibility_key?: string | null
  deployment_name?: string
  deployment_id?: string
}

export function targetKey(target: DeploymentTarget) {
  return JSON.stringify([target.cluster_name, target.namespace, target.responsibility_key ?? 'namespace'])
}

export function availableTargets(deployments: DeploymentTarget[], existing: DeploymentTarget[] = []) {
  const targets = new Map<string, DeploymentTarget>()
  for (const deployment of deployments) {
    if (deployment.responsibility_key !== null) targets.set(targetKey(deployment), deployment)
  }
  for (const item of existing) targets.delete(targetKey(item))
  return [...targets.values()]
}
