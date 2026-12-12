# Security Model

RHACS CVE Manager uses OpenShift-authenticated spoke frontends plus a hub backend. Authorization is driven by namespace annotations and group membership, not by an application-managed team table.

See [Deployment](deployment/spoke.md) for spoke setup details and [User Guide](user-guide.md) for the operational workflows that sit on top of this model.

## Authentication Flow

```mermaid
sequenceDiagram
    participant User
    participant OAuth as oauth-proxy
    participant Injector as auth-header-injector
    participant Nginx as spoke nginx
    participant Hub as hub backend

    User->>OAuth: Open route
    OAuth->>OAuth: OpenShift OAuth login
    OAuth->>Injector: Forward request<br/>X-Forwarded-User / Email / Groups / Access-Token
    Injector->>Injector: Resolve namespace annotations,<br/>OpenShift groups, and fullName
    Injector->>Nginx: Forward request<br/>X-Forwarded-Namespaces / Namespace-Emails / Groups / Full-Name
    Nginx->>Hub: Proxy /api/*<br/>X-Api-Key + X-Forwarded-*
    Hub->>Hub: Validate API key
    Hub->>Hub: Auto-provision spoke user
    Hub->>Hub: Map SEC_TEAM_GROUP to sec_team
    Hub-->>Nginx: API response
    Nginx-->>OAuth: Response
    OAuth-->>User: Response
```

## RBAC Source of Truth

Namespace access is derived from Kubernetes namespace annotations read by the spoke `auth-header-injector`.

### Annotation Sources

| Annotation | Meaning |
|-----------|---------|
| `rhacs-manager.io/users` | Comma-separated usernames with access to that namespace |
| `rhacs-manager.io/groups` | Comma-separated OpenShift groups with access to that namespace |
| `rhacs-manager.io/escalation-email` | Per-namespace escalation recipient |

The injector lowercases usernames and groups when building its cache. It refreshes namespace annotations every `CACHE_TTL_SECONDS` and caches OpenShift group lookups per access token for `GROUP_CACHE_TTL_SECONDS`.

If refreshing the annotations fails, the injector keeps the previous data for up to three refresh intervals (`3 x CACHE_TTL_SECONDS`, 15 minutes by default). After that it **fails closed**: it forwards no annotation-based namespaces or escalation emails until a refresh succeeds, and logs `namespace cache stale` at most once per minute. This keeps revoked annotations from staying in effect while the Kubernetes API is unreachable. Wildcard (`ALL_NAMESPACES_GROUPS`) and sec-team access come from the user's groups, so they are not affected.

## How Groups Are Resolved

When `X-Forwarded-Access-Token` is present, the injector calls:

```text
/apis/user.openshift.io/v1/users/~
```

It reads the returned `groups` array and merges:

- user-based namespaces from `rhacs-manager.io/users`
- group-based namespaces from `rhacs-manager.io/groups`

If no groups were resolved from the OpenShift user API, the injector can reuse `X-Forwarded-Groups` from oauth-proxy as a fallback — but only when `TRUST_FORWARDED_GROUPS=true`. That header is client-controllable, so the fallback is **disabled by default**: a client could otherwise spoof sec-team / all-namespaces group membership whenever the API returns no groups. With the flag off, the inbound `X-Forwarded-Groups` header is stripped before the request reaches the upstream. Enable the fallback only when the injector exclusively receives traffic from oauth-proxy.

If the OpenShift user API call itself fails (error or timeout), the injector **fails closed**: it answers `503` with `Retry-After: 5` and does not forward the request. Forwarding with empty groups would drop group-based namespaces, wildcard access, and sec-team membership, and the backend would persist the downgraded role. Failures are not cached, so the next request retries the lookup. A request whose client disconnects during the lookup is dropped the same way, without caching.

The injector also reads the caller's `fullName` from the same OpenShift user API lookup and emits it as `X-Forwarded-Full-Name` (used only for display). This value is **always server-resolved**: any inbound `X-Forwarded-Full-Name` is stripped before processing, so a client cannot spoof another person's display name. When the lookup yields no name, the header is omitted and the backend falls back to the username.

The caller's email is resolved the same way. oauth-proxy only knows `<user>@cluster.local`, which is not a mailbox, so the injector strips any inbound `X-Forwarded-Email` and reads `extra.email` from each of the user's OpenShift `Identity` objects (`/apis/user.openshift.io/v1/identities/<name>`), using its own service account. This requires the `get` verb on `identities` in the `user.openshift.io` group, which the Helm chart grants to the injector's ClusterRole. The OpenShift identity provider must map an email claim (for OIDC, `claims.email`). The lookup has a single 5 second deadline; on failure the header is omitted, the entry is retried after 5 seconds, and the backend keeps the user's stored address.

## Role Hierarchy

The backend does not infer `sec_team` from namespace visibility. It uses group mapping.

| Capability | `team_member` | Wildcard all-namespace user | `sec_team` |
|-----------|----------------|-----------------------------|------------|
| Read CVEs in own scope | Yes | Yes | Yes |
| Read all namespaces | No | Yes | Yes |
| Thresholds bypassed for normal list visibility | Opt-in per request | Opt-in per request | Yes |
| Create risk acceptances (single-namespace, auto-approved) | Yes | Yes | No |
| Approve/reject multi-team risk acceptances (`all` or multi-namespace) | No | No | Yes |
| Create and resolve remediations | Yes | Yes | Yes |
| Create badges | Yes | Yes | No |
| Edit settings / audit / priorities | No | No | Yes |

!!! note
    Wildcard users are still `team_member`. They become fleet-visible because the injector emits `X-Forwarded-Namespaces: *`, not because the backend changes their role.

## Data Scoping

The backend materializes the authenticated user as `CurrentUser` with:

- persisted identity fields from the app DB
- `namespaces` from `X-Forwarded-Namespaces`
- `has_all_namespaces` when the spoke sends `*`
- `can_see_all_namespaces` when `is_sec_team` or `has_all_namespaces`

### CVEs

- `sec_team` queries all CVEs without threshold filtering.
- Other users are limited to their namespaces and use the configured CVSS and EPSS thresholds.
- Wildcard users can query the full fleet but still use non-security-team thresholds.
- Any user can drop the threshold floor for their own view with `ignore_thresholds=true` (the **Show all CVEs** switch). Thresholds are a noise filter, not an access control: the opt-out never widens namespace visibility, and background notifications keep using the global thresholds.

### Risk acceptances

- `sec_team` can access all records.
- Creators can always access their own records.
- Other team members can access a record when its scoped namespaces overlap their namespace set.
- Scope mode `all` is visible to any user who has at least one namespace.

### Escalations

- Escalations are stored per `(cve_id, namespace, cluster_name, level)`.
- Non-`sec_team` users only see escalations in their scope.
- Wildcard users can see escalations across the fleet.

### Badges

- Ordinary team members list only their own badges.
- Users who can see all namespaces can list all badges.
- Badge data is scoped either to:
  - an explicit namespace and cluster
  - the creator's current namespace list captured at creation time
  - all namespaces, but only for wildcard all-namespace users who created an unscoped badge

### Remediations

- Remediations are namespace-scoped and stored uniquely per `(cve_id, namespace, cluster_name)`.
- Users need namespace access to read or update them.
- Deletion is limited to the creator or `sec_team`, and only while the remediation is `open` or `wont_fix`.

### Namespace snapshots (notification targeting)

Namespace visibility is request-scoped and authorizes every request. Background jobs cannot see requests, so each sign-in also stores the user's current namespaces in `user_namespace_snapshots`. This snapshot:

- is used **only** to decide who receives team notifications (weekly team digest, new relevant CVE alerts), never for access control;
- is ignored once it is older than `TEAM_NOTIFICATION_ACTIVE_DAYS`;
- may be stale when access was revoked since the last sign-in. To limit what a stale snapshot can reveal:
    - in-app alerts store the namespaces they are about, not their names in the text. On read (list, unread count, and mark-read), an alert is hidden unless the reader still sees one of those namespaces, and its text names only the namespaces the reader still sees;
    - the team digest email contains only counts and links, never CVE IDs, component names, or namespace names.

Wildcard and `sec_team` users do not receive team CVE alerts (they would get one per newly visible CVE org-wide).

## Threshold Bypass Rules

Some CVEs remain visible even if they do not meet the active thresholds.

| Condition | Always visible for non-`sec_team` users? |
|----------|-------------------------------------------|
| Manual priority exists | Yes |
| Active risk acceptance exists (`requested` or `approved`) | Yes |
| Below thresholds with no priority and no active risk acceptance | No, unless the user opts out with `ignore_thresholds=true` |

## Audit Log

The audit log (`audit_log` table in the app DB) records who changed what. Only `sec_team` can read it (`/audit-log` page, `GET /api/audit-log`, Excel export). Each entry stores the acting user, an `action`, an `entity_type`, an `entity_id`, a JSON `details` object, and a UTC timestamp.

### Actions that write an entry

Every entry is written in the same transaction as the change itself, so a failed request leaves no entry. `details` never contains comment bodies, remediation notes, or risk acceptance justifications; the only free text it can hold is a remediation `wont_fix_reason`. User references in `details` are stable user ids (`*_id` keys), resolved to the current display name on read.

<div class="rhacs-audit-actions" markdown="1">

| Action | Entity type | Trigger | `details` |
|--------|-------------|---------|-----------|
| `priority_created` | `cve_priority` | Sec team sets a manual CVE priority | none |
| `priority_updated` | `cve_priority` | Sec team changes a priority | none |
| `priority_deleted` | `cve_priority` | Sec team removes a priority | none |
| `risk_acceptance_created` | `risk_acceptance` | A user requests a risk acceptance | none |
| `risk_acceptance_updated` | `risk_acceptance` | The creator edits a risk acceptance | none |
| `risk_acceptance_auto_approved` | `risk_acceptance` | Additionally on create, update, or import when the scope covers a single namespace | none |
| `risk_acceptance_imported` | `risk_acceptance` | A confirmed Excel import creates a risk acceptance (one entry per record) | none |
| `risk_acceptance_reviewed` | `risk_acceptance` | Sec team approves or rejects | `status` |
| `risk_acceptance_assigned` | `risk_acceptance` | Sec team assigns a reviewer | `assigned_to_id` |
| `risk_acceptance_deleted` | `risk_acceptance` | Creator or sec team deletes a risk acceptance | none |
| `risk_acceptance_expired` | `risk_acceptance` | Scheduler: an approved risk acceptance passes its expiry date. The entry has no user | `old_status`, `new_status` |
| `remediation_created` | `remediation` | A remediation is created (one entry per namespace and responsibility) | `cve_id`, `namespace`, `cluster_name`, `responsibility_key`, `assigned_to_id` |
| `remediation_updated` | `remediation` | Status, assignee, target date, or notes change; an update that changes nothing writes no entry | only the changed parts: `old_status`/`new_status`, `wont_fix_reason`, `assigned_to_id`, `old_target_date`/`target_date`, `notes_changed` (flag only) |
| `remediation_auto_resolved` | `remediation` | Scheduler: StackRox no longer reports the CVE in that namespace. The entry has no user | `old_status`, `new_status` |
| `remediation_deleted` | `remediation` | Creator or sec team deletes a remediation | none |
| `suppression_rule_created` | `suppression_rule` | A user requests a suppression rule | none |
| `suppression_rule_updated` | `suppression_rule` | The creator (while `requested`) or sec team edits a suppression rule | none |
| `suppression_rule_reviewed` | `suppression_rule` | Sec team approves or rejects | `status` |
| `suppression_rule_deleted` | `suppression_rule` | The creator (while `requested`) or sec team deletes a suppression rule | none |
| `escalation_comment_created` | `escalation` | Sec team comments in the escalation workspace | `cve_id`, `comment_id`, `cluster_name`, `namespace`, `level` |
| `escalation_comment_deleted` | `escalation` | A comment linked to an escalation is deleted | `cve_id`, `comment_id`, `cluster_name`, `namespace` |
| `responsibility_rule_created` | `responsibility_rule` | Sec team confirms platform-managed image repositories for a deployment (bulk assignment: one entry per new rule) | `cluster_name`, `namespace`, `deployment_id`, `deployment_name`, `repositories`, `bulk_repository` (bulk only) |
| `responsibility_rule_updated` | `responsibility_rule` | Sec team replaces the confirmed repositories of a rule, or a bulk assignment adds a repository (one entry per extended rule; already assigned rules get none) | `cluster_name`, `namespace`, `deployment_id`, `old_repositories`, `new_repositories`, `bulk_repository` (bulk only) |
| `responsibility_rule_deleted` | `responsibility_rule` | Sec team deletes a rule; existing remediations keep their responsibility | `cluster_name`, `namespace`, `deployment_id`, `deployment_name`, `old_repositories` |
| `cve_aliases_updated` | `cve` | Sec team changes the aliases of a CVE; saving unchanged aliases writes no entry | `aliases` |
| `cve_subscribed` | `cve` | A user subscribes to a CVE | none |
| `cve_unsubscribed` | `cve` | A user ends an existing subscription | none |
| `settings_updated` | `global_settings` | Sec team saves the global settings | `min_cvss`, `min_epss` |
| `digest_manual_send` | `settings` | Sec team sends the weekly digest manually | `triggered_by_id` |
| `notification_preferences_updated` | `user` | A user saves their notification preferences | `categories` |

</div>

Not audited: read access, ordinary CVE and risk acceptance comments, badges, namespace contacts, notifications and emails, automatic escalations, and sign-ins. Older entries can carry action names that the app no longer writes; the UI shows them as plain text.

### Retention

Audit entries are kept indefinitely. No scheduled job deletes or archives them, and the UI and API offer no delete operation. They are part of the app DB and therefore of its [backups](deployment/backup.md), which follow the backup retention window. Removing old entries is a manual database operation.

## Frontend Pod Network Boundary

Only oauth-proxy authenticates requests. The other listeners in the frontend pod trust the `X-Forwarded-*` identity headers they receive: nginx (`8080`) also attaches the spoke API key, auth-header-injector (`8081`) trusts `X-Forwarded-User`, and the MCP sidecar (`8001`) trusts all forwarded identity headers. A client that reached one of these ports directly could act as any user, including `sec_team` or wildcard namespace access.

The chart therefore creates a NetworkPolicy (`frontendNetworkPolicy.enabled`, on by default, hub and spoke) that admits ingress to the frontend pod only on the oauth-proxy ports: `8443` and, when MCP plain HTTP is enabled, `mcp.plainHttp.port` / `spoke.mcp.plainHttp.port`. The internal hops run over pod loopback and are not affected. Kubelet probes come from the node, which NetworkPolicy does not block on OpenShift (OVN-Kubernetes). Disable the policy only if an equivalent one is managed outside the chart.

## Spoke-to-Hub Trust Boundary

- The hub trusts spoke requests only after constant-time `X-Api-Key` validation.
- Once the key matches, the hub trusts the `X-Forwarded-User`, `X-Forwarded-Groups`, and `X-Forwarded-Namespaces` values as sent. Anyone holding a spoke API key can therefore act as any user, including `sec_team` or wildcard namespace access. Keep the key inside the proxy chain; never hand it to clients, CI jobs, or scripts.
- `X-Forwarded-Cluster` is trusted the same way. A key holder could already claim any namespaces directly, so the origin header adds no new capability. API keys are not bound to clusters.
- Cross-cluster visibility (`CROSS_CLUSTER_ACCESS_SETS`) matches the origin cluster's usernames and groups against namespace annotations on peer clusters. Any admin of a cluster in a set can create matching users or groups there and gain those peer namespaces, so only group clusters that share an identity provider and admin trust. Stale annotation data (older than 15 minutes) fails closed to the origin cluster only.
- `X-Forwarded-User` is required in spoke mode.
- `spoke:<username>` is used as the stored user ID to avoid collisions with direct OIDC users.
- Namespace escalation emails sent from the injector are written into the app DB so the hub can reuse them for notifications and escalations.
