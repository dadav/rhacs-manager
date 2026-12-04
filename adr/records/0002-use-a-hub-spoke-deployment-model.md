# 0002. Use a hub-spoke deployment model

- Recorded: 2026-12-04
- Retrospective: yes
- Original decision date: unknown
- Supersedes: None

## Status

Accepted

## Context

RHACS Manager serves users on several OpenShift clusters that are all secured by one StackRox Central. CVE data lives in the Central database, and users authenticate against the OpenShift OAuth server of the cluster they work on. Namespace access is expressed on each cluster (namespace annotations and OpenShift groups). The architecture resolves that access locally on each cluster, which avoids giving a central component Kubernetes credentials for every cluster.

Alternatives as assessed at recording:

- A full application stack per cluster: duplicates the app database, splits workflow state (risk acceptances, remediations, comments) across clusters, and multiplies Central DB connections.
- A single central frontend only: would need a centralized identity setup across clusters and a remote design for resolving per-cluster namespace access, including credentials for every cluster.

## Decision

- One **hub** runs the backend API, the scheduler worker, the application database connection, and the read-only connection to the StackRox Central database.
- Each **spoke** cluster runs only a frontend pod: oauth-proxy with the OpenShift provider, the auth-header-injector sidecar that resolves the user's groups and namespace scope on that cluster, nginx serving the SPA and proxying API calls to the hub with a spoke API key, and an optional MCP sidecar (see ADR 0010).
- The hub's own frontend uses the same multi-container pod pattern as a spoke.
- A single Helm chart, `deploy/helm/rhacs-manager/`, with `mode: hub | spoke` is the only supported deployment method for both roles.

## Consequences

- Workflow state (risk acceptances, remediations, comments) lives in one shared database for all clusters. Which records a user sees is still decided by authorization (ADR 0004).
- Identity and namespace scope are resolved where the user signs in; the hub trusts forwarded headers only from callers holding a configured spoke API key (see ADR 0004).
- The hub is a single point of failure for all clusters; spokes cannot work offline.
- Spoke-to-hub network reachability and API key distribution are deployment prerequisites.
- Chart changes must keep both modes working, because both share one chart and one frontend pod template.

## References

- [deploy/helm/rhacs-manager/values.yaml](../../deploy/helm/rhacs-manager/values.yaml) (`mode`)
- [deploy/helm/rhacs-manager/templates/frontend-deployment.yaml](../../deploy/helm/rhacs-manager/templates/frontend-deployment.yaml)
- [deploy/helm/rhacs-manager/templates/_helpers.tpl](../../deploy/helm/rhacs-manager/templates/_helpers.tpl) (`rhacs-manager.oauthProxyPodSpec`)
- [deploy/helm/rhacs-manager/templates/worker-deployment.yaml](../../deploy/helm/rhacs-manager/templates/worker-deployment.yaml)
- [frontend/nginx.conf.spoke](../../frontend/nginx.conf.spoke)
- [auth-header-injector/main.go](../../auth-header-injector/main.go)
- [docs/architecture.md](../../docs/architecture.md)
