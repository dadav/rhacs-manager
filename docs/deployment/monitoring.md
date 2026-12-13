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

These metrics carry `affected_cluster` and `affected_namespace` labels and therefore describe each team's security posture. They are kept apart from the technical metrics above (ADR 0012):

- separate Prometheus registry, served on a separate worker port (`worker.metrics.port`, default `9090`, path `/metrics`); they never appear on the API port
- no application-level authentication: the chart renders a `NetworkPolicy` that admits the port only from namespaces matching `worker.metrics.allowedNamespaceSelector` (default: `openshift-user-workload-monitoring`)
- computed every 5 minutes by the `business_metrics` scheduler job from the app database; the only StackRox read is the first-seen lookup for resolved remediations
- labels are the affected cluster and namespace plus bounded categories only, never user names, CVE IDs or image names

!!! warning "Who can read these numbers"
    Anyone who can query the Prometheus instance sees every team's figures. Restrict access to that Prometheus accordingly. If your cluster does not enforce `NetworkPolicy`, or your Prometheus cannot be admitted by a namespace selector, set `worker.metrics.enabled: false`.

Prometheus only holds data from the first scrape on. The baseline before a pilot comes from the dashboard CVE trend (`cve_snapshots`), not from Prometheus.

### Metric catalog

| Metric | Labels | Meaning |
| --- | --- | --- |
| `rhacs_manager_users_total` | `role` | Known users by role |
| `rhacs_manager_users_active` | `window`, `role`, `kind` | Users active in the trailing window (`1d`, `7d`, `30d`). `kind="visited"`: signed in; `kind="acted"`: wrote at least one audit entry |
| `rhacs_manager_namespace_active_users` | `affected_cluster`, `affected_namespace`, `window` | Team members who signed in within the window with access to the namespace. Sec-team and wildcard users are excluded, otherwise every namespace would look active |
| `rhacs_manager_audit_actions` | `action`, `role` | Cumulative audit entries by action and actor role (`role="system"` for scheduler actions). Organization-wide |
| `rhacs_manager_remediations` | `affected_cluster`, `affected_namespace`, `status` | Remediations by status |
| `rhacs_manager_remediations_overdue` | `affected_cluster`, `affected_namespace` | Open or in-progress remediations past their target date |
| `rhacs_manager_escalations` | `affected_cluster`, `affected_namespace`, `level` | Active escalation cases at their current level: one case per CVE, cluster and namespace, counted once at its highest level (the same count as the escalation workspace and the dashboard) |
| `rhacs_manager_risk_acceptances` | `affected_cluster`, `affected_namespace`, `status` | Risk acceptances by target location. One acceptance counts once per target pair; `mode=all` uses `affected_cluster="*"`, `affected_namespace="*"` |
| `rhacs_manager_open_cves` | `affected_cluster`, `affected_namespace`, `severity`, `kind` | CVE counts from the newest daily `cve_snapshots` rows. `kind="total"` ignores thresholds, `kind="visible"` applies them. `affected_cluster="*"`, `affected_namespace="*"` is the org-wide deduplicated count |
| `rhacs_manager_cve_snapshot_date_timestamp_seconds` | | Date (UTC midnight) of the snapshot behind `rhacs_manager_open_cves` |
| `rhacs_manager_remediation_duration_seconds_sum` / `_count` | `affected_cluster`, `affected_namespace`, `span`, `resolution` | Resolved remediations. `span="exposure"`: first StackRox sighting of the CVE until resolution (real effect); `span="workflow"`: remediation created until resolution (time in the app). `resolution="auto"`: resolved by the scheduler because StackRox no longer reports the CVE |
| `rhacs_manager_business_metrics_last_success_timestamp_seconds` | | Last successful refresh; absent before the first one |

Only label combinations that occur are exported; a namespace without remediations has no `rhacs_manager_remediations` series.

The location labels are named `affected_cluster` and `affected_namespace` on purpose. Prometheus and the Prometheus Operator attach `namespace` (the namespace of the scraped worker pod), `pod`, `job`, `instance` and similar target labels to every series, and multi-cluster setups often add an external `cluster` label. A business label with one of those names would clash: the operator keeps its own value and renames ours to `exported_namespace`. Every series would then carry `namespace="rhacs-manager"`, filters on `namespace` would match nothing useful, and `sum by (namespace)` would merge all teams.

!!! note "Migrating existing queries"
    Unreleased development builds leading up to 0.52.0 (used for early pilots) exported these labels as `cluster` and `namespace`. After a standard scrape the business namespace arrived as `exported_namespace`, while `namespace` held the worker's own namespace. Rewrite saved queries, dashboards and alerts as follows:

    - `namespace=` or `exported_namespace=` (business namespace) becomes `affected_namespace=`
    - `cluster=` (business cluster) becomes `affected_cluster=`
    - `by (cluster, namespace)` or `by (cluster, exported_namespace)` becomes `by (affected_cluster, affected_namespace)`

    Series scraped before the upgrade keep the old label names, so queries spanning the upgrade need both forms, for example with `label_replace`. `rhacs_manager_escalations` also changed meaning: it now counts each case once at its current level instead of every level row, so its sum drops for cases that went through several levels.

### KPI queries

| KPI | PromQL |
| --- | --- |
| Weekly active users | `sum(rhacs_manager_users_active{window="7d",kind="visited"})` |
| Users who act, not only read | `sum(rhacs_manager_users_active{window="7d",kind="acted"}) / sum(rhacs_manager_users_active{window="7d",kind="visited"})` |
| Namespaces with an active team | `count(rhacs_manager_namespace_active_users{window="7d"} > 0)` |
| Self-service share of actions (last 7 days) | `sum(increase(rhacs_manager_audit_actions{role="team_member"}[7d])) / sum(increase(rhacs_manager_audit_actions{role!="system"}[7d]))` |
| Remediations resolved per week | `sum(increase(rhacs_manager_remediation_duration_seconds_count{span="workflow"}[7d]))` |
| Overdue backlog per namespace | `sum by (affected_cluster, affected_namespace) (rhacs_manager_remediations_overdue)` |
| Open escalations | `sum by (level) (rhacs_manager_escalations)` |
| Visible open CVEs, org-wide | `sum(rhacs_manager_open_cves{affected_cluster="*",affected_namespace="*",kind="visible"})` |
| Change of visible critical CVEs over 30 days | `delta(rhacs_manager_open_cves{affected_cluster="*",affected_namespace="*",kind="visible",severity="critical"}[30d])` |
| Mean exposure time per namespace (days) | `sum by (affected_cluster, affected_namespace) (rhacs_manager_remediation_duration_seconds_sum{span="exposure"}) / sum by (affected_cluster, affected_namespace) (rhacs_manager_remediation_duration_seconds_count{span="exposure"}) / 86400` |
| Mean exposure time of remediations resolved in the last 30 days (days) | `sum(increase(rhacs_manager_remediation_duration_seconds_sum{span="exposure"}[30d])) / sum(increase(rhacs_manager_remediation_duration_seconds_count{span="exposure"}[30d])) / 86400` |
| Stale business metrics | `time() - rhacs_manager_business_metrics_last_success_timestamp_seconds > 900` |

The audit and duration series are cumulative totals recomputed from the database, exported as gauges. `increase()` treats them like counters, which holds while they only grow. When a value drops (a remediation is reopened, a record is deleted), Prometheus reads that as a counter reset and overstates `increase()` for windows that span the drop. For exact numbers over a period, compare two points in time with `x - x offset 30d` instead.

### Grafana dashboard

An importable dashboard **RHACS Manager · Business Overview** visualizes the whole catalog above: [rhacs-manager-dashboard.json](rhacs-manager-dashboard.json). It is a classic Grafana dashboard JSON that uses only built-in panels (stat, time series, bar gauge, table) and no plugins or alert rules.

**Prerequisites**

- Grafana with a Prometheus data source scoped to one RHACS Manager installation. The dashboard was tested with Grafana 12.3.1 and Prometheus 3.8.0.
- Prometheus must scrape the worker business metrics port: `backend.monitoring.enabled` and `worker.metrics.enabled` are `true`, and the Prometheus namespace matches `worker.metrics.allowedNamespaceSelector` (see [Helm Configuration](#helm-configuration)).

**Import**

1. In Grafana open **Dashboards > New > Import** and upload the JSON file.
2. Select the Prometheus data source that holds the business metrics. Every panel is bound to this data source at import time.
3. Import once per data source. The dashboard has the fixed UID `rhacs-manager-business`; to import it a second time for another Prometheus, change the name and UID in the import dialog.

The dashboard opens with the last 30 days and refreshes every 5 minutes, matching the `business_metrics` refresh interval.

**Sections**

| Section | Content |
| --- | --- |
| Overview | Visible and critical CVEs (org-wide), overdue remediations, active escalations, weekly active users, age of the business metrics (orange after 15 minutes) |
| Vulnerability Landscape | CVEs by severity, critical CVEs, total vs. visible, change of visible critical CVEs over 30 days (`x - x offset 30d`), top 10 namespaces by visible CVEs, snapshot date |
| Remediation & Risk Management | Remediations by status, escalations by level, overdue remediations per namespace, risk acceptances by status (global and per target pair), mean exposure vs. workflow time, exposure table per location, resolutions by `auto`/`manual` |
| Adoption & Self-Service | Users by role, visited vs. acted, active users by role, namespaces with active teams, top 10 active namespaces, audit actions by role and by action |
| Data Quality | Collapsed: age of the business metrics and of the daily CVE snapshot over time |

**Filters**

- **Cluster** and **Namespace** (multi-select, default All) filter every location panel by `affected_cluster` and `affected_namespace`. The namespace list depends on the selected clusters. The same namespace name on several clusters stays separate: location panels always group by cluster and namespace and label entries as `cluster / namespace`.
- **Activity Window** (`1d`, `7d` default, `30d`) applies to the activity panels. **Weekly Active Users** always uses `7d`.
- Panels marked **(org-wide)** ignore the Cluster and Namespace filters. Org-wide CVE counts come only from the deduplicated `affected_cluster="*"`, `affected_namespace="*"` series; location panels exclude those series. Never add per-namespace CVE or active-user values up: one CVE or user can count in several namespaces.
- Risk acceptances with `mode=all` appear only in the global panel. The location panel counts target pairs, so one acceptance with three targets counts three times.

!!! warning "Filters are not access control"
    The Cluster and Namespace filters only narrow the view. Anyone with access to the data source or the dashboard can select every cluster and namespace or query Prometheus directly. Restrict access to the data source as described in [Who can read these numbers](#business-metrics).

**Cumulative values**

Durations, resolutions and audit actions are all-time totals recomputed from the app database, marked *cumulative* in the panel titles. Mean durations divide the aggregated `_sum` by the aggregated positive `_count` and are shown in days; resolutions are counted once, via `span="workflow"`. The dashboard does not apply `increase()` or `rate()` to these gauges (see the note on counter resets above).

**Empty data**

- Before the first successful refresh every panel shows *No data*. Gaps in the time series mean missing measurements; they are never filled with zeros.
- Only label combinations that occur are exported, so a location without remediations, escalations or active users does not appear in the bar gauges and tables.
- Single-value panels query the end of the selected time range, not the last available sample anywhere in that range. Totals show `0` for an empty selection only when the exporter reports a successful refresh (CVE totals: when a daily snapshot exists); otherwise they stay empty.
- The 30-day change stays empty until Prometheus holds 30 days of data.

**Retention and daily snapshots**

- History in the dashboard starts with the first scrape and ends at the retention of the Prometheus behind the data source. The 30-day default range and the 30-day comparison need at least 30 days of retention; on OpenShift User Workload Monitoring it is set in the `user-workload-monitoring-config` ConfigMap.
- CVE panels read the newest daily `cve_snapshots` rows, which the worker re-exports on every refresh. CVE lines therefore change once per day, after the daily snapshot job; **CVE Snapshot Date** shows which day the values belong to, and **CVE Snapshot Age** in Data Quality rises above two days when a daily run was missed.
- CVE history from before the first scrape is only available in the app dashboard trend (`cve_snapshots`).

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
