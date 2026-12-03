# Architecture

## Hub-Spoke Model

RHACS CVE Manager uses a hub-spoke deployment model aligned with how Red Hat Advanced Cluster Security (RHACS) operates across multiple OpenShift clusters.

```mermaid
graph LR
    subgraph "Hub Cluster (Admin)"
        BE["FastAPI Backend"]
        FE_HUB["Hub Frontend Pod"]
        FE_HUB_MCP["MCP Server (optional sidecar)"]
        APP_DB[("App DB")]
        SX_DB[("StackRox Central DB")]
    end

    subgraph "Spoke Cluster A"
        OP_A["oauth-proxy"]
        NR_A["auth-header-injector"]
        FE_A["Spoke Frontend"]
        MCP_A["MCP Server (optional sidecar)"]
    end

    subgraph "Spoke Cluster B"
        OP_B["oauth-proxy"]
        NR_B["auth-header-injector"]
        FE_B["Spoke Frontend"]
        MCP_B["MCP Server (optional sidecar)"]
    end

    FE_HUB --> BE
    FE_HUB_MCP -->|"X-Api-Key<br/>X-Forwarded-*"| BE
    BE --> APP_DB
    BE --> SX_DB

    OP_A --> NR_A
    NR_A --> FE_A
    NR_A --> MCP_A
    FE_A -->|"X-Api-Key<br/>X-Forwarded-*"| BE
    MCP_A -->|"X-Api-Key<br/>X-Forwarded-*"| BE

    OP_B --> NR_B
    NR_B --> FE_B
    NR_B --> MCP_B
    FE_B -->|"X-Api-Key<br/>X-Forwarded-*"| BE
    MCP_B -->|"X-Api-Key<br/>X-Forwarded-*"| BE
```

**Hub cluster** runs the full stack: FastAPI backend, frontend SPA, and has access to both databases. Only administrators access the hub directly. An optional MCP server sidecar (for OpenShift Lightspeed integration) runs inside the frontend pod using a dedicated lightweight image (`rhacs-manager-mcp-server`), sharing the same oauth-proxy + auth-header-injector chain. Nginx exposes the MCP endpoint at `/mcp`.

**Spoke clusters** run a frontend pod (nginx serving the SPA) with an oauth-proxy sidecar for OpenShift OAuth and an auth-header-injector sidecar that reads K8s namespace annotations to determine user access. All API requests are proxied from the spoke nginx to the hub backend, authenticated via API key. When MCP is enabled, the MCP server runs as an additional sidecar (using the same dedicated `rhacs-manager-mcp-server` image) in the same frontend pod, ensuring namespace resolution happens on the spoke cluster where the annotations live. OpenShift Lightspeed connects to the `/mcp` endpoint on the spoke's frontend Route.

## Dual Database Design

The application maintains two separate database connections via SQLAlchemy async engines:

```mermaid
graph TB
    BE["FastAPI Backend"]
    APP[("App DB (RW)<br/>rhacs_manager")]
    SX[("StackRox Central DB (RO)<br/>central_active")]

    BE -->|"AppSessionLocal<br/>read-write"| APP
    BE -->|"StackRoxSessionLocal<br/>read-only"| SX
```

### App Database (read-write)

Managed by Alembic migrations. Stores all application state:

| Table | Purpose |
|-------|---------|
| `users` | User accounts (OIDC subject ID, username, email, role) |
| `risk_acceptances` | Risk acceptance requests with scope and status |
| `risk_acceptance_comments` | Discussion threads on risk acceptances |
| `cve_priorities` | Manually prioritized CVEs (set by sec team) |
| `cve_comments` | Discussion threads on individual CVEs |
| `escalations` | Triggered escalation records (CVE, namespace, cluster, level, timestamp) |
| `global_settings` | CVSS/EPSS thresholds, escalation rules, digest config |
| `notifications` | In-app notification records |
| `badge_tokens` | SVG badge token configuration |
| `audit_log` | Administrative action audit trail |
| `activity_events` | ACS activity console events (24-hour retention), one row per `(cluster, namespace)` pair |
| `activity_snapshots` | Last normalized deployment and image snapshot compared by the activity collector |
| `activity_collector_state` | Singleton: collection status and the committed high-water event id |

### StackRox Central Database (read-only)

Owned by RHACS. The application queries it for live CVE data. Key views and tables used:

- **`image_cves_v2`** -- primary view joining CVE data with component and fixability info
- **`deployments`** -- active deployments
- **`deployments_containers`** -- container-to-image mapping
- **`image_component_v2`** -- software components in images
- **`images_v2`** -- flattened image model introduced in ACS 4.11

### The ACS 4.11 dual image model

ACS 4.11 introduced a flattened image model. Image-keyed rows now exist in one of
two shapes, never both:

- **v2 model** -- `image_cves_v2.imageidv2` / `image_component_v2.imageidv2` point at
  `images_v2.id` (a UUID), reached from `deployments_containers.image_idv2`.
- **legacy model** -- `image_cves_v2.imageid` holds the sha256 digest, reached from
  `deployments_containers.image_id`.

Since the 4.11 upgrade, **all new scan data is written only to the v2 model**. The
legacy rows (and the whole `images` table) are frozen snapshots that grow staler over
time. Queries must therefore prefer v2 rows and fall back to legacy rows only for
images that have not been rescanned into the v2 model yet.

That rule is encoded once, in the `CVE_ROWS_CTE` fragment in
`backend/app/stackrox/queries/_common.py`. Every deployment-joined query builds on it
and aliases it as `ic`:

```sql
-- Standard query pattern:
WITH cve_rows AS (...)   -- CVE_ROWS_CTE
FROM deployments d
JOIN cve_rows ic ON ic.deployments_id = d.id
LEFT JOIN image_component_v2 comp ON comp.id = ic.componentid
```

!!! warning "Never join `image_cves_v2` on `imageid` alone"
    `JOIN image_cves_v2 ic ON ic.imageid = dc.image_id` was the pre-4.11 pattern. It now
    reads only the frozen legacy side: it shows CVEs that no longer exist and misses
    everything found after the upgrade. Use `CVE_ROWS_CTE`.

    The legacy join chain (`image_cve_edges` -> `image_cves` -> `image_component_cve_edges`)
    remains incorrect for this schema, as does `image_components` (incompatible IDs).

Since ACS 4.11.6 Central prunes the legacy side: in our cluster the `images` table shrank
to a handful of rows and the `image_cve_edges` / `image_component_edges` tables are
empty. The fallback branch of `CVE_ROWS_CTE` is kept for those few images but almost
everything comes from the v2 model.

### Vulnerability feed per finding (ACS 4.11.6+)

`image_cves_v2.origin` records which vulnerability feed produced a row (StackRox
`VulnOrigin`: Red Hat, OSV, Debian, Ubuntu, Alpine, Oracle, Amazon, Photon, SUSE, or
other). Rows scanned before 4.11.6 have `NULL`. A CVE often comes from several feeds that
disagree on severity and CVSS; CVE-level values are the `MAX` across feeds, and the CVE
detail page lists each feed's rating. `CVE_ROWS_CTE` carries the column (ACS 4.11.6+).

### CISA KEV and ransomware signals (RHACS 5.0+)

RHACS 5.0 added two nullable booleans to `image_cves_v2`: `cvebaseinfo_cisakev` (CISA
Known Exploited Vulnerabilities catalog) and `cvebaseinfo_knownransomwarecampaign`. Like
scores, they are stored per image row. `app/stackrox/threat_signals.py` keeps one value
per CVE and flag in process memory, which is why RHACS 5.0.0 is the minimum supported
release:

1. Only v2-model rows (`images_v2` joined by `imageidv2`) of every feed count. Legacy-only
   CVEs stay unknown.
2. Per CVE and independently per flag, NULL values are ignored and the rows of the most
   recently scanned image win (`scan_scantime DESC NULLS LAST`, so dated rows precede
   undated ones). Rows tied at that time are OR-ed.
3. No eligible row means unknown (`null`), which the UI never shows as safe.

The cache has its own refresh task and lock (every 5 minutes, 30 second bound, 60 second
retry). A snapshot is served for at most 15 minutes after its last successful refresh.
Unlike the score cache it never falls back: without a fresh snapshot, opted-in views
answer `503 threat_signals_unavailable`.

Only interactive views opt in, explicitly (`fetch_filtered_cves(include_kev=True)` and
the image, detail, and dashboard routes). They capture one snapshot per request: CISA KEV
CVEs join the `always_show` threshold bypass, `kev_only` / `ransomware_only` filter on it,
and the responses carry `is_kev` / `known_ransomware_campaign`. The cache never decides
membership: the scoped SQL still does. The only scheduled job that opts in is the daily
`cve_snapshot`; notifications, digests, alerts, subscriptions, escalations, and badges
never read the cache and keep the previous threshold policy.

Image views (`/api/cves/by-image`, `/api/cves/by-image/{image_id}/cves`,
`/api/images/{image_id}`) take their CVE membership from `fetch_filtered_cves` in the same
scope (for one image restricted to the namespaces running it) and pass it to SQL as an
explicit `allowed_cve_ids` array, so suppression, remediated hiding, and the KEV bypass
match the CVE list. An empty set returns nothing.

### Scope-independent CVE scores

StackRox stores severity, CVSS, and EPSS per image row, and only images that get
rescanned pick up a feed update. Aggregating the rows of one scope would show a stale
score in a cluster whose images were not rescanned yet (for example 0.0 there, 8.1
org-wide). The app therefore uses one score per CVE everywhere
(`app/stackrox/effective_scores.py`):

1. Only v2-model rows with a known feed (`origin IS NOT NULL`) count.
2. Per CVE, feed, and component name, the rows from the most recently scanned image
   (`images_v2.scan_scantime`) win. Rows tied at that time take the highest value. The
   component is part of the key because one feed rates the same CVE differently per
   package.
3. The highest value per feed is the feed rating (CVE detail, **Rating per data source**).
   The highest value across feeds is the CVE score.

Each process (backend replicas and worker) loads this map at startup and refreshes it
every 5 minutes. All loads run one at a time under a lock, so an older query result can
never replace a newer one. `CVE_ROWS_CTE` joins it in through bound array parameters
(`effective_score_params()`), replacing only the score columns, so lists, image views,
CVE detail, dashboard charts, threshold filtering, escalations, alerts, and snapshots
all agree while row membership stays scoped. The image **Top CVSS** card is the highest
score in the image's CVE list (not StackRox's per-image `topcvss`), and MTTR by severity
buckets remediated CVEs by the same CVE severity (`get_cve_severity_and_first_seen`). CVEs without a map entry (only
pre-4.11.6 or legacy rows) and queries before the first load use the raw row values.

!!! note "`images_v2.digest` is not unique"
    The same digest can appear under several pull specs. Any lookup by digest must pick a
    single row (`ORDER BY (scanstats_componentcount > 0) DESC, lastupdated DESC LIMIT 1`).
    `images_v2.scanstats_componentcount > 0` is the canonical probe for "this image has v2
    scan data".

## Authentication Modes

The backend supports three authentication modes, evaluated in order:

```mermaid
flowchart TD
    REQ["Incoming Request"] --> DEV{"DEV_MODE=true?"}
    DEV -->|Yes| DEV_USER["Use DEV_USER_* env vars<br/>Sync to DB"]
    DEV -->|No| API_KEY{"Valid X-Api-Key?"}
    API_KEY -->|Yes| SPOKE["Spoke Proxy Mode<br/>Read X-Forwarded-* headers<br/>Resolve role from groups"]
    API_KEY -->|No| OIDC["OIDC JWT<br/>Validate Bearer token<br/>Look up user in DB"]
```

### 1. Dev Mode

When `DEV_MODE=true`, the user is created/synced from environment variables on every request. No authentication headers are required. Namespace access is controlled via `DEV_USER_NAMESPACES` (format: `ns1:cluster1,ns2:cluster2` or `*` for all namespaces).

### 2. Spoke Proxy Mode

Activated when the request has a valid `X-Api-Key` header matching one of `SPOKE_API_KEYS`. The backend reads identity from headers injected by the oauth-proxy and auth-header-injector:

| Header | Purpose |
|--------|---------|
| `X-Forwarded-User` | Username, the stable identity (required) |
| `X-Forwarded-Email` | Real email address from the OpenShift Identity `extra.email`, resolved server-side by auth-header-injector (the oauth-proxy placeholder `<user>@cluster.local` and any inbound value are stripped). Omitted when unknown; the backend then keeps the stored address |
| `X-Forwarded-Full-Name` | Display full name from the OpenShift User `fullName`, resolved server-side by auth-header-injector (any inbound value is stripped). Optional; display falls back to the username |
| `X-Forwarded-Groups` | Comma-separated group list |
| `X-Forwarded-Namespaces` | Comma-separated `namespace:cluster` pairs or `*` (set by auth-header-injector) |
| `X-Forwarded-Namespace-Emails` | Comma-separated `namespace:cluster=email` pairs (set by auth-header-injector) |
| `X-Forwarded-Cluster` | Origin cluster name (the injector's `CLUSTER_NAME`, inbound values overwritten). Selects the peer clusters from `CROSS_CLUSTER_ACCESS_SETS` |

If the user belongs to the group specified by `SEC_TEAM_GROUP`, they get the `sec_team` role; otherwise they are a `team_member`. Separately, users may receive wildcard namespace visibility via `X-Forwarded-Namespaces: *`. Users are auto-provisioned with ID `spoke:<username>`.

When `CROSS_CLUSTER_ACCESS_SETS` puts the origin cluster in a set, the backend appends the namespaces annotated for the user (or their groups) on the peer clusters. It reads them from a per-process index of StackRox `namespaces.annotations` (`app/stackrox/namespace_access.py`, refreshed every 5 minutes, dropped when older than 15 minutes). See [Cross-cluster visibility](configuration.md#cross-cluster-visibility).

### 3. OIDC JWT

For direct hub access in production. The `Authorization: Bearer <token>` header is validated against the OIDC issuer. Users must already exist in the database.

## Spoke Auth Flow (Detailed)

```mermaid
sequenceDiagram
    participant User
    participant OAuth as oauth-proxy
    participant NR as auth-header-injector<br/>(:8081)
    participant Nginx as Spoke nginx<br/>(:8080)
    participant MCP as MCP Server<br/>(:8001, optional)
    participant Hub as Hub Backend

    User->>OAuth: Access route
    OAuth->>OAuth: OpenShift OAuth login
    OAuth->>NR: Request + X-Forwarded-User/Email/Groups
    NR->>NR: Resolve user/group namespace annotations + escalation-email annotation
    NR->>Nginx: Request + X-Forwarded-Namespaces + X-Forwarded-Namespace-Emails

    alt /api/* requests (SPA)
        Nginx->>Hub: /api/* + X-Api-Key + X-Forwarded-*
        Hub-->>Nginx: API response
    else /mcp requests (Lightspeed)
        Nginx->>MCP: /mcp + X-Forwarded-*
        MCP->>Hub: REST API + X-Api-Key + X-Forwarded-*
        Hub-->>MCP: API response
        MCP-->>Nginx: MCP response
    end

    Hub->>Hub: Validate API key (constant-time)
    Hub->>Hub: Resolve role from groups (sec_team check)
    Hub->>Hub: Auto-provision user (spoke:username)
    Nginx-->>OAuth: Response
    OAuth-->>User: Response
```

## Namespace-Based Access

Namespace access is derived from Kubernetes RBAC, not from an application-managed team model. The auth-header-injector sidecar on each spoke cluster reads namespace annotations and populates forwarded headers:

- `rhacs-manager.io/users`: comma-separated usernames
- `rhacs-manager.io/groups`: comma-separated group names
- `rhacs-manager.io/escalation-email`: escalation contact email for the namespace

The auth-header-injector emits:

- `X-Forwarded-Namespaces`: `namespace:cluster` pairs or `*` for wildcard all-namespace access
- `X-Forwarded-Namespace-Emails`: `namespace:cluster=email` pairs

**`CurrentUser` carries:**

- `id`, `username`, `full_name`, `email`, `role` (persisted in DB)
- `display_name` (derived: trimmed `full_name`, else `username`)
- `namespaces: list[tuple[str, str]]` (from `X-Forwarded-Namespaces` header plus peer-cluster namespaces from `CROSS_CLUSTER_ACCESS_SETS`, NOT persisted)
- `is_sec_team` (derived from `sec_team_group` config via `X-Forwarded-Groups`)
- `has_all_namespaces` (derived from wildcard `*` access)
- `can_see_all_namespaces` (`is_sec_team or has_all_namespaces`)

### Identity vs. display name

`username` is the **stable identity**: it is globally unique (case-insensitive),
never changes silently, and is what `@mention` resolution and audit records key
on. `full_name` is a **mutable, non-unique** human name synced from the identity
provider (OIDC `name`/`given_name`+`family_name`, or the OpenShift User
`fullName` in spoke mode). Everything user-facing shows `display_name`
(`full_name` or the `username` fallback); usernames appear only as a secondary
disambiguator inside user pickers. Full names are adopted on the user's next
sign-in and never wiped back to null by a later login that lacks the claim.
`email` follows the same rule: a login without an address (missing claim or
header) never overwrites a stored one. A new user without an address gets a
placeholder (`<user>@spoke.local`) that mail validation rejects, so that user
receives in-app notifications only.

`ALL_NAMESPACES_GROUPS` on the spoke injector maps one or more OpenShift groups to wildcard namespace access. This does not grant sec-team-only permissions.

## Data Model

### User Roles

| Role | Access |
|------|--------|
| `team_member` | See CVEs in their namespaces (from `X-Forwarded-Namespaces`), create risk acceptances, create badges |
| `sec_team` | See all CVEs, set priorities, review risk acceptances, configure settings |

Users with `has_all_namespaces=true` keep the `team_member` role but can query all namespaces. They still follow non-sec-team threshold filtering and cannot perform sec-team-only actions.

### CVE Visibility Logic

CVE visibility uses conjunctive threshold filtering:

1. A CVE must meet **both** `min_cvss_score` **and** `min_epss_score` thresholds to appear in non-sec views, including wildcard all-namespace users
2. **Exception**: CVEs with a manual priority or active risk acceptance always appear regardless of thresholds
3. The sec team sees all CVEs that pass the thresholds

### Risk Acceptance Scoping

Risk acceptances target specific resources via the `scope` field:

| Mode | Targets | Description |
|------|---------|-------------|
| `all` | (none) | Applies to all instances of the CVE in the user's accessible namespaces |
| `namespace` | `cluster_name`, `namespace` | Specific namespace(s) |
| `image` | `cluster_name`, `namespace`, `image_name` | Specific image(s) |
| `deployment` | `cluster_name`, `namespace`, `deployment_id` | Specific deployment(s) |

Active acceptances are unique by `(cve_id, scope_key)` where `scope_key` is a deterministic MD5 hash of the normalized scope.

### Escalation Rules

Escalation rules are stored in `global_settings.escalation_rules` as a JSON array. Each rule defines:

```json
{
    "severity_min": 4,
    "epss_threshold": 0.0,
    "days_to_level1": 7,
    "days_to_level2": 14,
    "days_to_level3": 21
}
```

A rule matches a CVE when both thresholds are met (`severity >= severity_min` and `EPSS >= epss_threshold`; a threshold of `0` imposes no constraint). When several rules match, the strictest one applies: highest `severity_min`, then highest `epss_threshold`.

The scheduler checks CVE ages against these rules and creates escalation records scoped by `(cve_id, namespace, cluster_name, level)`.

When a namespace has no `rhacs-manager.io/escalation-email` annotation, escalation delivery falls back to `DEFAULT_ESCALATION_EMAIL` if configured, then to `MANAGEMENT_EMAIL`.

## Background Jobs

APScheduler runs recurring jobs in the single `worker` process, including:

| Job | Schedule | Purpose |
|-----|----------|---------|
| Escalation check | Periodic | Evaluate escalation rules against CVE ages, create namespace-scoped escalation records |
| Weekly digest | Weekly (configurable day) | Send summary email to `MANAGEMENT_EMAIL` |
| CVE subscription diff | Hourly (minute 10) | Compare each subscription's stored state (`cve_subscriptions.state`) with StackRox and notify that subscriber |
| CVE subscription email | Daily 07:20 UTC | Opt-in summary of `cve_subscription_events` (counts and one link only, at most one per user per day) |
| Activity collection | Every 10 seconds | Sample ACS deployments and image scans and store activity console events |

CVE subscriptions have two emitters. Workflow events (comments, priorities, risk acceptances, remediations, escalations) are broadcast to every subscriber inside the originating transaction. StackRox data changes are computed per subscriber by the hourly diff from a pair-keyed state (scores, and per `(namespace, cluster)` the affected image pull specs and fixable components); pairs entering or leaving a subscriber's scope are absorbed silently. Every notification carries the `(namespace, cluster)` pairs it is about, so the notifications endpoint hides it from readers who lost access.

### ACS activity console

```mermaid
flowchart LR
    SX[("StackRox Central DB")] -->|"1 snapshot query<br/>every 10 s, 5 s budget"| W["worker: activity_collection"]
    W -->|"one transaction:<br/>events + snapshots + state"| APP[("App DB")]
    APP -->|"GET /api/activity<br/>scoped, cursor"| API["backend replicas"]
    API -->|"poll every 5 s<br/>while open"| UI["Browser console"]
```

- The worker reads one complete snapshot (`deployments` LEFT JOIN `deployments_containers` LEFT JOIN `images_v2`, no protobufs or CVE rows) in a short read-only session, normalizes it, and diffs it against `activity_snapshots`. The first successful run is a silent baseline. A failed or timed-out read is never treated as an empty snapshot.
- The collection holds `activity_collector_state` `FOR UPDATE` for its whole transaction, so event ids are assigned in commit order and `last_event_id` is a safe high-water mark. Failures roll back events, snapshots, and status together.
- Scan events are emitted once per `(namespace, cluster)` pair present before and after the change; inventory events carry only their own pair. Events older than 24 hours are deleted by the collector and filtered by the API.
- API replicas serve the feed from the app DB only; they never start the collector and never query StackRox for it. If the worker is down, the console still shows retained events and reports the collection as stale.
- This is sampling, not a change stream: several changes between two samples collapse into one observation.
