# MCP Server

RHACS Manager includes an optional [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) server that exposes CVE management capabilities as tools for AI assistants like **OpenShift Lightspeed**.

## Overview

The MCP server runs as an additional sidecar container in the frontend pod, reusing the existing `oauth-proxy → auth-header-injector` authentication chain. Nginx exposes a `/mcp` endpoint that proxies to the local MCP server, which translates MCP tool calls into RHACS Manager backend API requests.

This architecture ensures namespace resolution always happens on the cluster where the namespaces live; critical for spoke deployments where namespace annotations are local to the spoke.

```mermaid
graph LR
    A[OpenShift Lightspeed] -->|MCP over HTTPS| B[oauth-proxy :8443]
    B --> C[auth-header-injector :8081]
    C --> D[nginx :8080]
    D -->|"/mcp"| E[MCP Server :8001]
    D -->|"/api/"| F[Backend API]
    E -->|"REST API + X-Api-Key<br/>+ X-Forwarded-*"| F
    F --> G[StackRox DB]
    F --> H[App DB]
```

The MCP server forwards `X-Forwarded-Email` only when non-empty, preserving the backend's stored email when the injector has no address. Every backend request sends `Accept-Language: en` so tool errors are in English.

The auth-header-injector resolves the user's namespace scope from Kubernetes namespace annotations and injects `X-Forwarded-Namespaces` headers. Nginx forwards these to the MCP server, which then includes them (along with an `X-Api-Key`) when calling the backend.

The MCP server runs streamable HTTP in **stateless mode** (`stateless_http=True`): every request is self-contained and derives its auth context from the forwarded headers, with no in-memory session keyed by `Mcp-Session-Id`. This is required because the frontend pod runs with multiple replicas behind a Service without session affinity; consecutive MCP requests may land on different pods. Clients speaking MCP protocol `2026-07-28` are sessionless by design, so the flag only matters for older (handshake-era) clients.

## Configuration

The MCP server is configured via environment variables:

| Variable          | Default                                                    | Description                                                                                                                                                                                |
| ----------------- | ---------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `MCP_BACKEND_URL` | `http://localhost:8000`                                    | URL of the RHACS Manager backend API.                                                                                                                                                      |
| `MCP_PORT`        | `8001`                                                     | Port the MCP server listens on.                                                                                                                                                            |
| `MCP_READONLY`    | `false`                                                    | When `true`, only read-only tools are exposed.                                                                                                                                             |
| `MCP_API_KEY`     | (empty)                                                    | Shared secret for backend spoke proxy auth.                                                                                                                                                |
| `MCP_CA_BUNDLE`   | `/var/run/secrets/kubernetes.io/serviceaccount/ca.crt`     | Path to a CA bundle for TLS verification when calling the backend. Set to `false` to disable verification, or empty to use system defaults. Missing files fall back to default verification. |
| `MCP_LOG_LEVEL`   | `info`                                                     | Python logging level (`debug`, `info`, `warning`, `error`, `critical`).                                                                                                                    |
| `SSL_CERT_FILE`   | (empty)                                                    | Standard OpenSSL variable. When set, this file becomes the base trust store of the SSL context, and the `MCP_CA_BUNDLE` CA is added on top. The Helm chart points it at the injected cluster trusted CA bundle. |

## Available Tools

### Read-only tools (always available)

| Tool | Description and parameters |
| --- | --- |
| `get_security_overview` | Dashboard counts (including `stat_kev_cves` and `stat_ransomware_cves`), severity distribution, priority and high-EPSS CVEs, ranked `fix_first_cves`, fixability, aging, and risk-acceptance pipeline. Filters: `cluster`, `namespace`, `ignore_thresholds`. Chart-only fields `cve_trend`, `cve_history`, `epss_matrix`, `cluster_heatmap`, and `mttr_by_severity` are stripped. |
| `search_cves` | Filters: `search`, `severity`, `fixable`, `namespace`, `cluster`, `component`, `deployment`, `cvss_min`, `epss_min`, `age_min`, `age_max`, `prioritized_only`, `risk_status`, `remediation_status`, `fix_overdue`, `origin`, `show_remediated`, `show_suppressed`, `subscribed_only`, `ignore_thresholds`, `kev_only`, `ransomware_only`. Supports `sort_by`, `sort_desc`, `page`, `page_size` (default 20, max 200). Items carry `is_kev` and `known_ransomware_campaign` (`null` = unknown). |
| `get_cves_by_image` | Images grouped by CVE burden: totals, severity breakdown, max CVSS/EPSS, fixable counts, affected deployments, namespaces, and clusters. Filters: `cluster`, `namespace`, `search`, `severity`, `fixable`, `cvss_min`, `epss_min`, `component`, `image_name`, `origin`, `ignore_thresholds`, `kev_only`, `ransomware_only`. |
| `get_cve_detail` | Takes `cve_id`, optional `cluster` and `namespace` to narrow visibility. Includes `origin_ratings`, `is_subscribed`, `no_longer_affected`, components, timeline, links, risk acceptance, and `affected_deployments_list` with per-location remediation/suppression/acceptance flags. Includes `fix_available_since`, `is_kev`, `known_ransomware_campaign` and, for sec-team callers, `first_system_occurrence`. |
| `get_image_layers` | Takes `image_id` (StackRox UUID or digest), optional `cluster`, `namespace`, `ignore_thresholds`. Returns Containerfile instructions, metadata, and CVE summary. Use image IDs from CVE detail. |
| `get_fix_recommendations` | Component upgrade roll-up from `/api/cves/fixes`. Filters: `cluster`, `namespace`, `component`, `severity`, `fixable_only`, `prioritized_only`, `image_id`, `ignore_thresholds`, `kev_only`, `ransomware_only`; `page`, `page_size` (default 10, max 200). Keeps version choices and counts, caps each row's `cves` and `images` at 10; nested `cves` keep `is_kev` / `known_ransomware_campaign`. |
| `list_risk_acceptances` | Filters: `status` (`requested`, `approved`, `rejected`, `expired`), `cve_id`, `cluster`, `namespace`; `page`, `page_size` (default 20). |
| `list_remediations` | Filters: `status` (`open`, `in_progress`, `resolved`, `verified`, `wont_fix`), `cve_id`, `namespace`, `cluster`, `overdue`, `assigned_to` (user ID); `page`, `page_size` (default 20). `overdue=true` selects overdue open/in-progress records; false leaves all records. |
| `list_suppression_rules` | Filters: `status` (`requested`, `approved`, `rejected`), `type` (`component`, `cve`), `cve_id`; `page`, `page_size` (default 20). `cve_id` matches CVE-specific rules, not component rules that may also affect the CVE. |
| `get_escalations` | `upcoming=false` uses `/api/escalations/active/search`, with `level` and `contact_status` (`needs_action`, `contacted`, sec team only). `upcoming=true` uses `/api/escalations/upcoming/search`, with `next_level`, `severity`, `days_max`. Both accept `search`, `cluster`, `namespace`, `page`, `page_size` (default 20, max 100). Mode-specific filters apply only to their corresponding endpoint. |
| `get_settings` | Sec-team callers receive full settings including thresholds, escalation rules, `days_to_levelN_after_fix_available` anchors, `fix_overdue_threshold_days`, digest schedule, and management email. Other callers receive public thresholds. |
| `get_my_info` | Current user identity, role, and visible namespaces. |

Severity and CVSS come from the vulnerability feed, not NVD. `origin` accepts `other`, `osv`, `alpine`, `amazon`, `debian`, `oracle`, `photon`, `red_hat`, `suse`, and `ubuntu`. CVE detail exposes per-feed `origin_ratings`. Search results expose `origins`, `is_subscribed`, and `no_longer_affected`; `show_remediated=true` includes previously remediated CVEs no longer affecting the selected scope.

`ignore_thresholds=true` is a view-only noise filter opt-out and never widens namespace visibility. Subscriptions do not bypass thresholds. Search sorting supports `severity` (default), `cvss`, `epss_probability`, `affected_deployments`, `first_seen`, `published_on`, and `fix_available_since`; `sort_desc` defaults to true and prioritized CVEs always sort first. Use the EPSS-driven `impact_score` and dashboard `fix_first_cves` when advising what to fix first.

Risk acceptances, remediations, and suppression rules return an `items`, `total`, `page`, `page_size` envelope. The sidecar fetches the backend's filtered plain list and slices it locally; it does not send pagination parameters to those endpoints. Escalations use backend pagination. Active escalation responses include `contact_counts` and per-row `contacted` for sec-team callers only.

Fix recommendations preserve `target_version`, `fix_versions`, `target_uncertain`, all counts, and the envelope's `visible_cves` and `unmapped_cves`. `cves_truncated` and `images_truncated` count omitted entries per row. When `target_uncertain=true`, present **all `fix_versions`**, not only `target_version`: incomparable scanner versions mean the target may not fix every CVE.

### Write tools (disabled in readonly mode)

| Tool | Description and parameters |
| --- | --- |
| `create_risk_acceptance` | Accept a real vulnerability without an immediate fix: `cve_id`, `justification`, `scope_mode`, `scope_targets`, optional `expires_at`. Single-namespace scopes auto-approve; `all`/multi-namespace scopes require sec-team review. |
| `request_cve_suppression` | Request suppression of a false positive or inapplicable finding: `cve_id`, `reason`, `scope_mode`, `scope_targets`, optional `reference_url`. Team-member requests await review; sec-team callers approve directly. |
| `create_remediation` | Takes `cve_id`, `targets` (1 to 200 objects with `cluster_name` and `namespace`), optional `assigned_to` (user ID), `target_date` (`YYYY-MM-DD`), `notes`. Always uses `POST /api/remediations/batch`, creates all targets or none, and returns a list. |
| `update_remediation` | Replaces `update_remediation_status`. Takes `remediation_id`; optional `status`, `reason` (sent as `wont_fix_reason`), `assigned_to`, `target_date`, `notes`, `clear_fields`. Omitted or null arguments leave fields unchanged; `clear_fields` sends explicit nulls for `assigned_to`, `target_date`, or `notes`. At least one change is required; setting and clearing the same field is rejected. |
| `set_cve_subscription` | Takes `cve_id` and `subscribed`. Uses PUT to subscribe, DELETE to unsubscribe; returns `cve_id` and `subscribed`. Subscribing requires a visible affected deployment and allows at most 500 subscriptions per user. Both operations are idempotent; unsubscribing remains allowed after access is lost. |

Remediation status follows `open` → `in_progress` → `resolved`; resolved records can only reopen to `in_progress`. `wont_fix` requires `reason`; `verified` is only a legacy list filter. Assignee, target date, and notes are editable only while the current or requested status is `open` or `in_progress`.

## Prompts

Prompts seed the conversation with a tool sequence. The LLM calls the tools after the prompt is resolved. All prompts remain available in readonly mode.

| Prompt | Arguments | Workflow |
| --- | --- | --- |
| `triage_namespace` | `namespace`, optional `cluster` | Prioritized CVEs → overdue fixes → upcoming escalations → existing remediations → component fix recommendations. Carries cluster scope through every step. |
| `investigate_cve` | `cve_id` | CVE detail and blast radius → image layers → risk acceptances and remediations → CVE-specific suppression rules. |
| `weekly_security_review` | None | Dashboard → paginated upcoming escalations → pending risk-acceptance reviews → remediation work in flight. |

## Developer Access

Developers connect their own MCP client to the deployed endpoint with their own OpenShift identity. The server only speaks streamable HTTP at `/mcp`; there is no stdio entry point. Every call runs with the same visibility and permissions the developer has in the web UI, because the backend enforces them, not the MCP server.

### Deployment Requirements

An administrator has to prepare the deployment once:

- Enable MCP for the deployment that serves the developer's UI (`mcp.enabled` on the hub, `spoke.mcp.enabled` on a spoke; see [Helm Deployment](#helm-deployment)).
- Enable bearer-token login. The chart adds `--openshift-delegate-urls` and `--pass-user-bearer-token` to oauth-proxy only when [`plainHttp.enabled`](#plain-http) is `true` (`mcp.plainHttp.enabled` or `spoke.mcp.plainHttp.enabled`). With `mcp.enabled=true` alone, oauth-proxy does not accept bearer tokens and treats an MCP client as an unauthenticated browser session. The flags apply to the whole oauth-proxy container, so bearer tokens are then also accepted on the HTTPS port 8443 behind the existing frontend Route. Tradeoff: the same switch opens the plain HTTP Service port and sets `--cookie-secure=false` for the whole container, so the browser session cookie loses its `Secure` flag on the HTTPS Route as well. The administrator has to accept this before enabling it.
- Decide whether AI-driven changes are allowed. [Readonly mode](#readonly-mode) (`mcp.readonly` / `spoke.mcp.readonly`) is a server-side setting; developers cannot turn it off from the client.

Developers always use the existing HTTPS Route: `https://<frontend-route-host>/mcp`. The plain HTTP Service port is meant for in-cluster clients such as OpenShift Lightspeed; never expose it through a Route or an external load balancer without TLS.

Developers need:

- An OpenShift account on the cluster that runs this frontend (the hub cluster for the hub UI, the spoke cluster for a spoke UI) and the `oc` CLI.
- The same namespace access they have in the web UI. The auth-header-injector resolves namespace annotations from a cache refreshed every `CACHE_TTL_SECONDS` (fail-closed after three missed refreshes), so annotation changes take effect after the next refresh; sec-team membership comes from the configured group.

Never use the backend API key (`MCP_API_KEY`, `SPOKE_API_KEYS`), a service account token, or hand-written `X-Forwarded-*` headers as developer credentials. The proxy chain sets the identity headers; the API key is an infrastructure secret.

### Connect Claude Code

Replace the example API and frontend hostnames below with your cluster's addresses. Log in with your own account and keep the token in an environment variable:

```bash
oc login https://api.cluster.example.com:6443
export RHACS_MCP_TOKEN="$(oc whoami -t)"
```

Register the server for your current project only (`--scope local` stores it in `~/.claude.json` under the project path, not in version control):

```bash
claude mcp add --transport http --scope local rhacs-manager \
  https://rhacs-manager.apps.cluster.example.com/mcp \
  --header 'Authorization: Bearer ${RHACS_MCP_TOKEN}'
```

The single quotes are required: they store the literal placeholder `${RHACS_MCP_TOKEN}`, which Claude Code expands from the environment, instead of the token value. Use a variable name of your own as shown; Claude Code never expands some credential variables (for example `ANTHROPIC_API_KEY` or `HTTPS_PROXY`) toward remote servers. `claude mcp list` warns when the variable is not set.

Token renewal: OpenShift session tokens expire. The server does not support OAuth discovery or automatic token refresh, so after expiry run `oc login` again, re-export `RHACS_MCP_TOKEN`, and restart Claude Code.

Certificate trust: if the Route certificate is signed by a company CA that is not in your system trust store, point Claude Code at the CA before starting it. Never disable TLS verification.

```bash
export NODE_EXTRA_CA_CERTS=/path/to/company-ca.pem
```

### Smoke Test

1. Check the connection with `claude mcp list` or `/mcp` inside a session. The server must show as connected and list its tools.
2. Ask Claude Code to call `get_my_info`. Compare `username`, `role` (`team_member` or `sec_team`), `has_all_namespaces`, and the `namespaces` list (`namespace`, `cluster_name`) with what you see in the web UI.
3. Ask for a small `search_cves` call scoped to one of your namespaces, for example `cluster="cluster-a"`, `namespace="payments"`, `page_size=5`. The result contains only CVEs from namespaces you can see. For non-sec-team users it is also filtered by the global CVSS/EPSS thresholds unless `ignore_thresholds=true` is passed.

A namespace outside your scope returns no CVEs; it never widens visibility. In readonly mode only the read-only tools from [Available Tools](#available-tools) appear. The [Prompts](#prompts) (`triage_namespace`, `investigate_cve`, `weekly_security_review`) work the same for developers.

### Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| Login page or redirect to the OpenShift login instead of an MCP response | Bearer-token login is not enabled (see [Deployment Requirements](#deployment-requirements)), or the `Authorization` header is missing. Check `claude mcp list` for a missing-variable warning. |
| HTTP 401 or 403 | A token may be expired, revoked, or issued by a different cluster than the one serving the Route. Run `oc login` again, re-export the token, and restart Claude Code. A backend tool returning 403 can also indicate insufficient permissions for that action; compare the role and scope from `get_my_info` with the tool's requirements. |
| Tool error `No X-Forwarded-User header found` | The request reached the MCP sidecar without the proxy chain, for example through a direct port. Use the HTTPS Route. Locally, see [Local Development](#local-development). |
| Empty results | The namespace or cluster is outside your scope (compare with `get_my_info`), the cluster name is misspelled, or, for non-sec-team users, the CVEs are below the global thresholds (`ignore_thresholds=true` for this view only). |
| TLS or certificate errors | Company CA not trusted; set `NODE_EXTRA_CA_CERTS` as shown above. Do not disable verification. |
| Write tools missing | The server runs in [readonly mode](#readonly-mode). Ask an administrator; backend permissions still apply when write tools are enabled. |

## Local Development

Local development uses the dev-mode backend and is only meant for working on the MCP server itself. It proves nothing about production authorization.

Prerequisites: dependencies installed with `just install` and the local databases from the `justfile` defaults (`rhacs_manager` app DB, `central_active` StackRox DB) running.

```bash
# Terminal 1: backend only, as a regular dev user with one namespace
just dev-backend user payments:cluster-a

# Terminal 2: MCP server in readonly mode
just dev-mcp-readonly

# Or with write tools
just dev-mcp
```

The MCP server listens on `http://localhost:8001/mcp`. It requires a non-empty `X-Forwarded-User` header on every tool call, so a local client has to send a synthetic one:

```bash
claude mcp add --transport http --scope local rhacs-manager-local \
  http://localhost:8001/mcp \
  --header 'X-Forwarded-User: dev-user'
```

The dev-mode backend (`DEV_MODE=true`) ignores forwarded headers and always uses the `DEV_USER_*` identity set by `just dev-backend`. Changing the header changes neither identity nor scope; restart the backend with other arguments instead (for example `just dev-backend sec` for the sec team).

The server binds to `0.0.0.0` and trusts the header without authentication. Run it only on an isolated machine or network that others cannot reach, and never use synthetic headers against a deployed instance.

## Helm Deployment

The MCP server runs as a sidecar container in the frontend pod using its own dedicated lightweight image (`rhacs-manager-mcp-server`). When enabled, the frontend pod grows from 3 containers (oauth-proxy, auth-header-injector, nginx) to 4 (adding mcp-server). The MCP endpoint is exposed at `/mcp` on the existing frontend Route; no additional Services or Routes are needed.

### Hub Mode

```yaml
mcp:
  enabled: true
  readonly: false # set to true for read-only mode
  secret:
    create: true # chart creates the secret from stringData below
    name: rhacs-manager-mcp
    stringData:
      MCP_API_KEY: "<key matching a backend SPOKE_API_KEYS entry>"
```

The `MCP_API_KEY` must match one of the `SPOKE_API_KEYS` configured on the backend. The MCP server calls the backend directly via the in-cluster service URL.

By default (`secret.create: true`) the chart creates the `rhacs-manager-mcp` secret for you, and an empty `MCP_API_KEY` fails the install with a clear error. To manage the secret yourself, set `secret.create: false` and pre-create a secret named `rhacs-manager-mcp` containing an `MCP_API_KEY` key.

### Spoke Mode

```yaml
spoke:
  mcp:
    enabled: true
    readonly: true
```

In spoke mode, the MCP server uses the same `HUB_API_URL` and `SPOKE_API_KEY` from the spoke secret to reach the hub backend; identical to how the spoke frontend proxies `/api/` requests.

### Cluster Trusted CA Bundle

The hub route certificate is typically signed by the cluster's ingress or enterprise CA, not by the OpenShift service CA. To make TLS verification against the hub work out of the box, the chart creates a ConfigMap labeled `config.openshift.io/inject-trusted-cabundle: "true"` (`rhacs-manager-mcp-trusted-cabundle`). The Cluster Network Operator injects the cluster-wide trusted CA bundle (system roots plus any proxy `additionalTrustBundle`) into it, and the chart mounts it into the MCP server container with `SSL_CERT_FILE` pointing at it.

The MCP server's resulting trust store is the cluster trusted CA bundle plus the service CA from `MCP_CA_BUNDLE`. On non-OpenShift clusters the ConfigMap stays empty and the mount is harmless.

### Example

```bash
# Hub deployment with MCP enabled
helm upgrade --install rhacs-manager deploy/helm/rhacs-manager \
  -n rhacs-manager \
  --set mcp.enabled=true \
  --set mcp.readonly=true \
  --set mcp.secret.stringData.MCP_API_KEY=<key-matching-a-backend-SPOKE_API_KEYS-entry>

# Spoke deployment with MCP enabled
helm upgrade --install rhacs-manager deploy/helm/rhacs-manager \
  -n rhacs-manager \
  --set mode=spoke \
  --set spoke.mcp.enabled=true
```

## OpenShift Lightspeed Integration

Once the MCP server is enabled, configure OpenShift Lightspeed to connect to the `/mcp` endpoint on the frontend service using the cluster-internal FQDN.

### Prerequisites

The frontend service uses a serving certificate issued by the OpenShift service CA. To let OLS trust this certificate, create a ConfigMap with the `service.beta.openshift.io/inject-cabundle` annotation in the `openshift-lightspeed` namespace:

```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: rhacs-manager-serving-ca
  namespace: openshift-lightspeed
  annotations:
    service.beta.openshift.io/inject-cabundle: "true"
data: {}
```

### Configure OLSConfig

```yaml
apiVersion: ols.openshift.io/v1alpha1
kind: OLSConfig
metadata:
  name: cluster
spec:
  featureGates:
    - MCPServer
  ols:
    additionalCAConfigMapRef:
      name: rhacs-manager-serving-ca
  mcpServers:
    - name: rhacs-manager
      url: https://rhacs-manager-frontend.rhacs-manager.svc:8443/mcp
      headers:
        - name: Authorization
          valueFrom:
            type: kubernetes
```

The oauth-proxy authenticates the user via OpenShift OAuth, the auth-header-injector resolves their namespace scope from Kubernetes namespace annotations on the local cluster, and the MCP server forwards these identity headers to the backend. The user's OpenShift identity determines which namespaces and actions are available.

## Plain HTTP

By default the MCP endpoint is only reachable through the oauth-proxy HTTPS port (8443). If you need a plain HTTP port; for example when TLS is terminated at an external load balancer or ingress; enable `plainHttp`:

```yaml
# Hub
mcp:
  enabled: true
  plainHttp:
    enabled: true
    port: 8082  # default

# Spoke
spoke:
  mcp:
    enabled: true
    plainHttp:
      enabled: true
      port: 8082  # default
```

Traffic on the plain HTTP port still flows through the full oauth-proxy authentication chain, so `X-Forwarded-*` headers are set correctly. TLS is not used on the Service port itself, and oauth-proxy runs with `--cookie-secure=false`, which also drops the `Secure` flag from the session cookie issued on the HTTPS port.

Enabling `plainHttp` also configures `--openshift-delegate-urls` on oauth-proxy, which allows bearer token authentication in addition to the cookie-based OAuth flow. This is required for service-to-service clients like OpenShift Lightspeed, which forward the end user's bearer token with each request. The delegate URL performs a SubjectAccessReview checking that the user can create `selfsubjectaccessreviews`; a permission every authenticated OpenShift user has by default.

When using plain HTTP with OLS, the `additionalCAConfigMapRef` is no longer needed:

```yaml
mcpServers:
  - name: rhacs-manager
    url: http://rhacs-manager-frontend.rhacs-manager.svc:8082/mcp
    headers:
      - name: Authorization
        valueFrom:
          type: kubernetes
```

## Readonly Mode

When `MCP_READONLY=true`, write tools (`create_risk_acceptance`, `request_cve_suppression`, `create_remediation`, `update_remediation`, `set_cve_subscription`) are not registered. They will not appear in the tool list, preventing the AI assistant from attempting any mutations. Read-only tools and prompts remain available.

This is recommended for initial rollouts or environments where AI-driven changes are not yet approved.
