# Monitoring & Metrics

The backend and the worker expose technical Prometheus metrics on the same port as the API. These metrics are unauthenticated and carry no namespace data. Business KPIs with namespace labels are served separately by the worker, see [Business Metrics](#business-metrics).

## Endpoint

- Path: `/metrics`
- Port: same as the API (`backend.service.targetPort`, default `8000`)
- Excluded from scrape coverage: `/health`, `/ready`, `/metrics`

Enable or disable the endpoint via the backend `METRICS_ENABLED` environment variable (default `true`).

## Metrics

### HTTP requests

Auto-collected by [`prometheus-fastapi-instrumentator`](https://pypi.org/project/prometheus-fastapi-instrumentator/). Provides per-handler request count, in-progress gauges, and latency histograms.

### Scheduler jobs

Each APScheduler job is instrumented via `@instrument_job(...)` and emits:

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `rhacs_manager_scheduler_job_duration_seconds` | Histogram | `job` | Wall-clock duration of a job invocation |
| `rhacs_manager_scheduler_job_runs_total` | Counter | `job`, `status` | Total invocations, `status` is `success` or `failure` |
| `rhacs_manager_scheduler_job_last_success_timestamp_seconds` | Gauge | `job` | Unix timestamp of the last successful run |

Current `job` labels:

- `expiry_check`
- `expiry_warning`
- `escalation_check`
- `escalation_warning`
- `remediation_overdue_check`
- `remediation_auto_resolve`
- `weekly_digest`
- `team_cve_alerts`
- `team_digest`
- `cve_snapshot`
- `cve_subscription_diff`
- `cve_subscription_email`
- `notification_summary`
- `activity_collection` (every 10 seconds; a rising `failure` count or a stale last-success timestamp means the activity console shows **Collection delayed**)

Series for each job are pre-registered at startup so they appear in `/metrics` before the first invocation.

Only the **worker** runs the scheduler, so these series carry real values only on the worker's `/metrics` endpoint. The backend pods expose the same series names with no runs.

## Business Metrics

The worker also serves business KPIs for measuring adoption and effect (for example during a pilot). They answer three questions: are teams using the app, do they work their CVEs in it, and does the CVE exposure go down.

These metrics carry `cluster` and `namespace` labels and therefore describe each team's security posture. They are kept apart from the technical metrics above (ADR 0012):

- separate Prometheus registry, served on a separate worker port (`worker.metrics.port`, default `9090`, path `/metrics`); they never appear on the API port
- no application-level authentication: the chart renders a `NetworkPolicy` that admits the port only from namespaces matching `worker.metrics.allowedNamespaceSelector` (default: `openshift-user-workload-monitoring`)
- computed every 5 minutes by the `business_metrics` scheduler job from the app database; the only StackRox read is the first-seen lookup for resolved remediations
- labels are cluster, namespace and bounded categories only, never user names, CVE IDs or image names

!!! warning "Who can read these numbers"
    Anyone who can query the Prometheus instance sees every team's figures. Restrict access to that Prometheus accordingly. If your cluster does not enforce `NetworkPolicy`, or your Prometheus cannot be admitted by a namespace selector, set `worker.metrics.enabled: false`.

Prometheus only holds data from the first scrape on. The baseline before a pilot comes from the dashboard CVE trend (`cve_snapshots`), not from Prometheus.

### Metric catalog

| Metric | Labels | Meaning |
| --- | --- | --- |
| `rhacs_manager_users_total` | `role` | Known users by role |
| `rhacs_manager_users_active` | `window`, `role`, `kind` | Users active in the trailing window (`1d`, `7d`, `30d`). `kind="visited"`: signed in; `kind="acted"`: wrote at least one audit entry |
| `rhacs_manager_namespace_active_users` | `cluster`, `namespace`, `window` | Team members who signed in within the window with access to the namespace. Sec-team and wildcard users are excluded, otherwise every namespace would look active |
| `rhacs_manager_audit_actions` | `action`, `role` | Cumulative audit entries by action and actor role (`role="system"` for scheduler actions). Organization-wide |
| `rhacs_manager_remediations` | `cluster`, `namespace`, `status` | Remediations by status |
| `rhacs_manager_remediations_overdue` | `cluster`, `namespace` | Open or in-progress remediations past their target date |
| `rhacs_manager_escalations` | `cluster`, `namespace`, `level` | Active escalations by level |
| `rhacs_manager_risk_acceptances` | `cluster`, `namespace`, `status` | Risk acceptances by target location. One acceptance counts once per target pair; `mode=all` uses `cluster="*"`, `namespace="*"` |
| `rhacs_manager_open_cves` | `cluster`, `namespace`, `severity`, `kind` | CVE counts from the newest daily `cve_snapshots` rows. `kind="total"` ignores thresholds, `kind="visible"` applies them. `cluster="*"`, `namespace="*"` is the org-wide deduplicated count |
| `rhacs_manager_cve_snapshot_date_timestamp_seconds` | | Date (UTC midnight) of the snapshot behind `rhacs_manager_open_cves` |
| `rhacs_manager_remediation_duration_seconds_sum` / `_count` | `cluster`, `namespace`, `span`, `resolution` | Resolved remediations. `span="exposure"`: first StackRox sighting of the CVE until resolution (real effect); `span="workflow"`: remediation created until resolution (time in the app). `resolution="auto"`: resolved by the scheduler because StackRox no longer reports the CVE |
| `rhacs_manager_business_metrics_last_success_timestamp_seconds` | | Last successful refresh; absent before the first one |

Only label combinations that occur are exported; a namespace without remediations has no `rhacs_manager_remediations` series.

### KPI queries

| KPI | PromQL |
| --- | --- |
| Weekly active users | `sum(rhacs_manager_users_active{window="7d",kind="visited"})` |
| Users who act, not only read | `sum(rhacs_manager_users_active{window="7d",kind="acted"}) / sum(rhacs_manager_users_active{window="7d",kind="visited"})` |
| Namespaces with an active team | `count(rhacs_manager_namespace_active_users{window="7d"} > 0)` |
| Self-service share of actions (last 7 days) | `sum(increase(rhacs_manager_audit_actions{role="team_member"}[7d])) / sum(increase(rhacs_manager_audit_actions{role!="system"}[7d]))` |
| Remediations resolved per week | `sum(increase(rhacs_manager_remediation_duration_seconds_count{span="workflow"}[7d]))` |
| Overdue backlog per namespace | `sum by (cluster, namespace) (rhacs_manager_remediations_overdue)` |
| Open escalations | `sum by (level) (rhacs_manager_escalations)` |
| Visible open CVEs, org-wide | `sum(rhacs_manager_open_cves{cluster="*",namespace="*",kind="visible"})` |
| Change of visible critical CVEs over 30 days | `delta(rhacs_manager_open_cves{cluster="*",namespace="*",kind="visible",severity="critical"}[30d])` |
| Mean exposure time per namespace (days) | `sum by (cluster, namespace) (rhacs_manager_remediation_duration_seconds_sum{span="exposure"}) / sum by (cluster, namespace) (rhacs_manager_remediation_duration_seconds_count{span="exposure"}) / 86400` |
| Mean exposure time of remediations resolved in the last 30 days (days) | `sum(increase(rhacs_manager_remediation_duration_seconds_sum{span="exposure"}[30d])) / sum(increase(rhacs_manager_remediation_duration_seconds_count{span="exposure"}[30d])) / 86400` |
| Stale business metrics | `time() - rhacs_manager_business_metrics_last_success_timestamp_seconds > 900` |

The audit and duration series are cumulative totals recomputed from the database, exported as gauges. `increase()` treats them like counters, which holds while they only grow. When a value drops (a remediation is reopened, a record is deleted), Prometheus reads that as a counter reset and overstates `increase()` for windows that span the drop. For exact numbers over a period, compare two points in time with `x - x offset 30d` instead.

## Helm Configuration

The Helm chart deploys two Prometheus Operator resources, both gated by `backend.monitoring.enabled` (default `true`):

- a `ServiceMonitor` that scrapes `/metrics` on the backend Service's existing `http` port (HTTP request metrics)
- a `PodMonitor` that scrapes `/metrics` on the worker pod (scheduler job metrics). The worker has no Service, and the `PodMonitor` is only created when `worker.enabled` is `true`

Both share the scrape settings below.

```yaml
backend:
  monitoring:
    enabled: true
    serviceMonitor:
      additionalLabels: {}
      interval: 30s
      scrapeTimeout: 10s
      path: /metrics
      namespaceSelector: {}
```

| Key | Default | Description |
|-----|---------|-------------|
| `backend.monitoring.enabled` | `true` | Create the backend `ServiceMonitor` and the worker `PodMonitor` |
| `backend.monitoring.serviceMonitor.additionalLabels` | `{}` | Extra labels (e.g. for non-default Prometheus Operator `releaseSelectors`; not required on OpenShift User Workload Monitoring) |
| `backend.monitoring.serviceMonitor.interval` | `30s` | Scrape interval |
| `backend.monitoring.serviceMonitor.scrapeTimeout` | `10s` | Scrape timeout |
| `backend.monitoring.serviceMonitor.path` | `/metrics` | Metrics path on the backend |
| `backend.monitoring.serviceMonitor.namespaceSelector` | `{}` | Optional `namespaceSelector`; empty means the `ServiceMonitor`'s own namespace |

Set `backend.monitoring.enabled: false` when no Prometheus Operator is available.

The business metrics port is configured on the worker. When enabled, the `PodMonitor` gets a second endpoint for it.

```yaml
worker:
  metrics:
    enabled: true
    port: 9090
    allowedNamespaceSelector:
      matchLabels:
        kubernetes.io/metadata.name: openshift-user-workload-monitoring
```

| Key | Default | Description |
| --- | --- | --- |
| `worker.metrics.enabled` | `true` | Serve business metrics on the worker. Disabling removes the port, the `PodMonitor` endpoint and the `NetworkPolicy` |
| `worker.metrics.port` | `9090` | Container port of the business metrics endpoint |
| `worker.metrics.allowedNamespaceSelector` | UWM namespace | `namespaceSelector` of the only namespaces allowed to reach the port |

## OpenShift User Workload Monitoring

The default `additionalLabels: {}` works with OpenShift User Workload Monitoring (UWM). Ensure UWM is enabled in the cluster:

```bash
oc -n openshift-monitoring get configmap cluster-monitoring-config -o yaml
```

The `enableUserWorkload: true` flag must be set. The `ServiceMonitor` and `PodMonitor` are then picked up automatically from the `rhacs-manager` namespace.
