# 0012. Expose business metrics on a network-restricted worker port

- Recorded: 2026-12-09
- Retrospective: no
- Original decision date: 2026-12-09
- Supersedes: None

## Status

Accepted

## Context

A pilot phase needs measurable success criteria on three levels: usage (who signs in and who acts), workflow (remediations, escalations, risk acceptances, self-service share), and security effect (CVE stock, time to remediate). The operators want these numbers in Prometheus, broken down per cluster and namespace so pilot teams can be compared.

At recording, `/metrics` already exists on the backend API port and the worker port. It serves technical metrics (HTTP requests, scheduler jobs) from the `prometheus_client` default registry and is unauthenticated; it is reachable by anything that can reach the pods.

Per-namespace CVE counts, remediation backlogs, and risk-acceptance counts describe each team's security posture. Exposing them on the existing unauthenticated endpoint would hand that map to any pod in the cluster. The app's own authorization model (ADR 0004) cannot apply to a Prometheus scrape, because the scraper is a service, not a user with namespace scope.

Alternatives assessed:

- Same registry and port as the technical metrics: no protection for sensitive labels.
- Org-wide or cluster-level labels only: harmless, but the pilot cannot compare teams.
- Bearer token checked by the app, or a kube-rbac-proxy sidecar: authenticated, but adds a rotating secret or another sidecar and RBAC wiring for an endpoint that only the cluster monitoring stack reads.
- Event counters incremented in API handlers: spread across API replicas, reset on restart, and blind to history before the deployment.
- Computing on scrape: puts database queries, including a StackRox read, into the scrape path and its timeout.

## Decision

- Business KPIs are computed by one periodic scheduler job (`business_metrics`, every 5 minutes) in the single worker (ADR 0009) from the app database. The only StackRox read is the first-seen lookup for resolved remediations (exposure time). The CVE stock is taken from the newest `cve_snapshots` rows instead of a separate StackRox query, so it matches the dashboard trend.
- The job publishes an immutable snapshot to a custom collector in a dedicated `CollectorRegistry`. That registry is served by its own HTTP server on a separate worker port (`BUSINESS_METRICS_PORT`, chart value `worker.metrics.port`, default 9090). Business metrics are never registered in the default registry, so they never appear on the API port.
- The business metrics port has no application-level authentication. Its access control is a Kubernetes NetworkPolicy rendered by the chart whenever the port is enabled: only pods in namespaces matching `worker.metrics.allowedNamespaceSelector` (default: OpenShift user workload monitoring) may reach it. The worker's existing http port stays open as before.
- Labels are limited to cluster, namespace, and bounded categorical dimensions (role, status, level, severity, window, span, resolution, audit action). No user names, user ids, CVE ids, or image names are labels.
- Values are gauges of the current state or cumulative totals derived from the database. Rates and increases are computed in PromQL. A failed refresh keeps the last published snapshot and its last-success timestamp.
- The feature is permanent and on by default (`worker.metrics.enabled`). Disabling it removes the port, the env settings, the PodMonitor endpoint, and the NetworkPolicy together.

## Consequences

- The pilot can compare teams in Prometheus without adding authentication machinery to the app.
- Protection depends on the cluster's network plugin enforcing NetworkPolicy. Operators whose Prometheus cannot be admitted by a namespace selector must either adjust the selector or disable the feature; the chart offers no unauthenticated fallback.
- Anyone who can query the Prometheus instance sees every team's numbers. Access to that Prometheus is outside the app's authorization model.
- Prometheus has no data from before the first scrape. Baselines before the pilot come from the app (cve_snapshots trend), not from Prometheus.
- MTTR computation is shared between the dashboard and the metrics job (`services/mttr_service.py`).
- Values update at most every 5 minutes; the CVE stock updates once per day with the `cve_snapshot` job.

## References

- [backend/app/services/business_metrics.py](../../backend/app/services/business_metrics.py)
- [backend/app/services/mttr_service.py](../../backend/app/services/mttr_service.py)
- [backend/app/metrics.py](../../backend/app/metrics.py)
- [backend/app/tasks/scheduler.py](../../backend/app/tasks/scheduler.py) (`run_business_metrics`)
- [deploy/helm/rhacs-manager/templates/worker-metrics-networkpolicy.yaml](../../deploy/helm/rhacs-manager/templates/worker-metrics-networkpolicy.yaml)
- [deploy/helm/rhacs-manager/templates/worker-podmonitor.yaml](../../deploy/helm/rhacs-manager/templates/worker-podmonitor.yaml)
- [docs/deployment/monitoring.md](../../docs/deployment/monitoring.md)
- [ADR 0004](0004-derive-authorization-from-namespace-and-cluster-scope.md), [ADR 0009](0009-run-scheduled-jobs-in-a-single-dedicated-worker.md)
