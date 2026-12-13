# Hub Cluster Deployment

The hub cluster runs backend + frontend and stores application state.

## Upgrading to responsibility rules (migration 035)

Back up the application database, then stop previous backend and scheduler instances before running migration 035. Do not mix application versions. Existing remediations receive the `namespace` key. Verify the migration head, check **Responsibilities** as a security team user and confirm that previous findings still belong to the namespace team before configuring rules. No StackRox schema change is required.

Downgrade to 034 is refused while rules, platform workflows or duplicate legacy keys exist. Do not delete workflows to bypass the check. Prefer a forward fix. If a rollback requires restoring the backup, reconcile all writes since the backup first.

## What the Hub Deploys

- Backend (`rhacs-manager-backend`) on port 8000 — API replicas, no scheduler
- Worker (`rhacs-manager-worker`) — single-replica deployment running scheduler jobs (escalation checks, digest emails, auto-resolution, etc.)
- Frontend (`rhacs-manager-frontend`) on port 8080, reachable only through oauth-proxy (`8443`) via the frontend NetworkPolicy (`frontendNetworkPolicy.enabled`)
- Two routes:
  - `rhacs-manager` (frontend)
  - `rhacs-manager-api` (backend API)
- Backend secret (`rhacs-manager-backend-secret`)
- CNPG PostgreSQL cluster (app DB)

## Required Configuration

Each API replica keeps its own UI snapshots. The default backend memory request is `512Mi` and its limit is `1536Mi`. If you override `backend.resources`, check your limit before upgrading. Four concurrent organization-wide requests exceeded `512Mi` in local testing. Allow headroom for refreshes and live fallback queries. See [UI snapshot warmup](../development.md#ui-snapshot-warmup) for the read-only benchmark.

The backend expects these core values in `backend.secret.stringData`:

- `APP_DB_URL` or split vars (`APP_DB_HOST`, `APP_DB_USER`, `APP_DB_PASSWORD`, `APP_DB_NAME`)
- `SECRET_KEY`
- `DEV_MODE` (must be `false` in production)
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_TLS`, `SMTP_STARTTLS`, `SMTP_VALIDATE_CERTS`
- `APP_BASE_URL`
- `SPOKE_API_KEYS`
- `SEC_TEAM_GROUP`
- `MANAGEMENT_EMAIL`

Optional:

- `TEAM_NOTIFICATION_ACTIVE_DAYS` (default `"30"`): team notifications only go to users who signed in within this many days. Set it as a string, for example `--set-string backend.secret.stringData.TEAM_NOTIFICATION_ACTIVE_DAYS=14`.

See `examples/helm-values-hub-minimal.yaml` for a minimal values override.

## StackRox DB Password Secret

Copy `central-db-password` from `stackrox` to `rhacs-manager`:

```bash
oc get secret central-db-password -n stackrox -o json \
  | jq 'del(.metadata.namespace, .metadata.resourceVersion, .metadata.uid, .metadata.creationTimestamp)' \
  | oc apply -n rhacs-manager -f -
```

## Deploy

```bash
helm upgrade --install rhacs-manager deploy/helm/rhacs-manager \
  -n rhacs-manager --create-namespace \
  -f my-hub-values.yaml
```

Or render plain YAML:

```bash
just render-hub -f my-hub-values.yaml | oc apply -f -
```

## Verify

```bash
oc -n rhacs-manager get pods
oc -n rhacs-manager get routes
curl https://rhacs-manager-api.apps.hub.example.com/health
```

Expected health response:

```json
{ "status": "ok" }
```

## Monitoring

The chart deploys a Prometheus Operator `ServiceMonitor` by default (`backend.monitoring.enabled: true`) and exposes a named `metrics` port on the backend Service. See [Monitoring & Metrics](monitoring.md) for the available metrics and configuration knobs.
