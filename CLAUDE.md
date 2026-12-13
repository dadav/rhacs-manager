# RHACS Manager - CLAUDE.md

Project guide for coding agents working in this repository. Keep changes aligned with the existing architecture and verify backend, frontend, and docs before handing work back.

## Mission

RHACS Manager is a self-service CVE management app for OpenShift RHACS.

- Regular users see CVEs only in namespaces they are allowed to access.
- Security team users see organization-wide data and can perform sec-team-only actions.
- EPSS-driven prioritization is a core product rule, not a reporting detail.

## Stack Snapshot

```text
React 19 + Vite SPA -> FastAPI (Python 3.12) -> StackRox Central DB (read-only)
                                           -> App DB (read-write)
                                           -> SMTP

Spoke mode:
OpenShift OAuth -> oauth-proxy -> auth-header-injector (Go) -> nginx -> hub backend
```

- Frontend: `frontend/` using React 19, TypeScript, Vite, PatternFly 6, TanStack Query 5, `react-i18next`, `bun`
- Backend: `backend/` using FastAPI, SQLAlchemy 2 async, Alembic, Pydantic v2, `uv`
- Auth sidecar: `auth-header-injector/` in Go
- Docs: MkDocs Material
- Deployment: Helm chart in `deploy/helm/rhacs-manager/`

## Fast Paths

```bash
# Install dependencies
just install

# Run full dev stack as sec-team user
just dev

# Run full dev stack as regular user
just dev user
just dev user payments:cluster-a

# Backend only
just dev-backend

# Frontend only
just dev-frontend

# Core verification
just test
just lint
just build-frontend
just docs-build
```

Notes:

- `just dev` and `just dev-backend` run Alembic migrations automatically.
- Local defaults in `justfile` use `rhacs_manager` for the app DB and `central_active` for the StackRox DB.
- `just check` runs backend tests, frontend tests, lint, frontend build, and the docs build.

## Repo Map

| Path | Purpose |
| --- | --- |
| `backend/app/main.py` | FastAPI app entrypoint and router registration |
| `backend/app/config.py` | Environment-driven settings |
| `backend/app/database.py` | Dual database engine/session setup |
| `backend/app/auth/middleware.py` | Dev, spoke-proxy, and OIDC auth handling |
| `backend/app/stackrox/queries/` | All read-only StackRox SQL (package: `_common.py`, `core.py`, ...) |
| `backend/app/routers/` | API route modules |
| `backend/app/services/` | Business logic that should not live in routers |
| `backend/app/models/` | SQLAlchemy ORM models for app DB |
| `backend/app/tasks/scheduler.py` | APScheduler jobs |
| `backend/alembic/versions/` | Schema migrations |
| `frontend/src/api/client.ts` | Shared fetch wrapper |
| `frontend/src/utils/errors.ts` | Canonical user-visible error extraction |
| `frontend/src/pages/` | Route-level components, usually one file per route |
| `frontend/src/components/` | Shared UI pieces |
| `frontend/src/i18n/` | Translation JSON and i18n setup |
| `mcp-server/` | Lightweight MCP server sidecar for AI assistant integration |
| `auth-header-injector/main.go` | Namespace and group resolution sidecar |
| `deploy/helm/rhacs-manager/` | Single supported deployment method |
| `docs/` | MkDocs content |
| `docs/stylesheets/extra.css` | Centralized docs styling overrides |
| `justfile` | Local workflow commands |
| `adr/` | Architecture Decision Records: `overview.md` (process + current index), `template.md`, immutable `records/` |

## Architecture Decision Records

`adr/overview.md` holds the full process and the current status of every record. Agent duties:

- Before architectural work, read `adr/overview.md` and the accepted records that touch the area.
- Write a new ADR from `adr/template.md` for important architectural decisions: system boundaries, persistence, security or authorization model, operations model, and hard-to-reverse technology choices. Routine small implementation changes need no ADR.
- Add the new ADR and its `adr/overview.md` row in the same change. Number = highest existing number plus one; recheck against the current target branch right before committing to avoid collisions. Never reuse a number.
- From its first commit on any branch, a record in `adr/records/` is immutable: never edit, rename, or delete it, not even for status changes or typo fixes. Corrections, changes, and retirements are new ADRs. Uncommitted drafts may still be corrected.
- A replacement ADR fully supersedes its predecessors: it lists them under `Supersedes`, explains the change, and restates any retained part of the old decision. Mark the predecessor `Superseded` in the overview and link the replacement there; the predecessor file stays byte-for-byte unchanged.
- This file, `docs/`, and the code describe current behavior. When they conflict with an accepted ADR, investigate instead of treating the implementation as permission to override the ADR. An architectural change needs a new ADR plus consistent updates to this file and the docs in the same change.

## Task Planning

`todo.md` (repository root) is the central task index; plans live in `plans/`. Both are git-ignored local working files, so never link them from `docs/` or committed files.

- Before implementing a larger task, split it into small subtasks in `todo.md` that can each be verified separately, so no single step needs an oversized context.
- Store a plan for a larger task as `plans/<descriptive-name>.md` and reference it from its todo item. A plan states the goal, the verified starting point and invariants, the implementation steps, and the acceptance checks. Small tasks need no plan.
- Create a plan when its task is worked on, never as an empty placeholder, and never reference a plan file that does not exist.
- Tick a todo item only after its acceptance checks pass, and note the actual result briefly. Keep open questions, pending decisions, and follow-up tasks visible as items in `todo.md`.

## Hard Invariants

### StackRox query rules

These rules are easy to break and cause silent data errors.

- Always use `image_cves_v2` for CVE data.
- Always use `image_component_v2` for component data.
- Do not use the legacy join chain through `image_cve_edges`, `image_cves`, or `image_component_cve_edges` for this project.
- Do not use `image_components` — its IDs are incompatible with `image_cves_v2.componentid` and joins silently return 0 rows.
- Join `image_component_v2.id` to `image_cves_v2.componentid`.
- Group CVE list and detail aggregations by `ic.cvebaseinfo_cve`, not by `ic.id`.
- Never pick a fix version with SQL `MAX(ic.fixedby)` for new code: it compares strings (`1.9` > `1.10`). Use `rank_versions` / `compare_versions` in `backend/app/services/version_compare.py` (PEP 440 via `packaging` first, rpmvercmp with epoch as fallback; non-comparable values are kept and flagged, never dropped). CVE-level queries aggregate `fixed_by_candidates` (`FIXED_BY_CANDIDATES_SQL`) and collapse them with `pick_fixed_by` via `_row_with_fixed_by` in `stackrox/queries/_common.py`.
- `ic.severity` and `ic.cvss` are values from the row's vulnerability feed (Red Hat classification and Red Hat CVSS for Red Hat content; OSV, Debian, Ubuntu, etc. otherwise), not NVD data. NVD's score lives in `ic.nvdcvss` and is not used by the app. Never describe severity or the displayed CVSS as NVD-based.
- The feed per row is `ic.origin` (StackRox `VulnOrigin`, ACS 4.11.6+, NULL for rows scanned before 4.11.6). Map codes only via `app/stackrox/vuln_origin.py` (API names are `VulnOrigin` in `schemas/cve.py`). One CVE can carry different severity/CVSS from different feeds; CVE-level fields take `MAX` across feeds, and CVE detail exposes per-feed `origin_ratings`. Exports use the feed-agnostic `get_affected_components` so a component reported by two feeds stays one row; only CVE detail uses `get_affected_components_with_origin`. `other` also covers unknown (newer-ACS) origin codes in both the Python mapping and SQL; build SQL origin predicates only via `origin_filter_sql`.
- `image_cves_v2` has no `operatingsystem` column (dropped in ACS 4.11). OS lives on `image_component_v2.operatingsystem`.
- CISA KEV / known-ransomware flags (`cvebaseinfo_cisakev`, `cvebaseinfo_knownransomwarecampaign`, RHACS 5.0+, nullable) are read only through `app/stackrox/threat_signals.py`: per CVE and per flag the newest non-NULL v2 row by `scan_scantime DESC NULLS LAST` wins, ties `bool_or`, legacy-only = unknown (`None`, never "safe"). Own refresh task and lock, independent of `effective_scores` (never touch its state or failure handling). No fallback: no snapshot (cold failure, 60 s retry cooldown) or older than 900 s raises `ThreatSignalsUnavailable`; interactive views map it via `require_threat_signals` to `ApiError(503, "threat_signals_unavailable")`. Never embed the flags or a KEV bypass in `CVE_ROWS_CTE`/`VISIBILITY_HAVING`; `tests/test_threat_signals_pg.py` is the real-SQL check.
- CVE severity/CVSS/EPSS are scope-independent. StackRox stores them per image row and only rescanned images get feed updates, so a scoped `MAX` over raw rows shows stale scores. `app/stackrox/effective_scores.py` keeps a per-process map (refreshed every 5 min by a lifespan task in every process): per (CVE, feed, component name) the rows of the newest `images_v2.scan_scantime` win, ties take MAX, then MAX across components and feeds. `CVE_ROWS_CTE` joins it via unnest array params and replaces only the score columns (membership stays scoped). Every query interpolating `CVE_ROWS_CTE`/`EFFECTIVE_SCORES_CTE` must bind `**await effective_score_params()` (guarded by `tests/test_effective_scores_binding.py`). Keep `GROUP BY cve` in `EFFECTIVE_SCORES_CTE`: without it the unnest() row estimate makes the planner sort ~1M rows on disk (~1s slower). `origin_ratings` reads `cve_rows_raw` and overrides per feed with `feed_score`. All map loads (lifespan loop and on-demand) are serialized by `_load_lock` so an older result never overwrites a newer one. Never use StackRox's precomputed `images_v2.topcvss`/`image_component_v2.topcvss` (stale per image); image Top CVSS is the max of the effective CVE list. `tests/test_effective_scores_pg.py` is the only real-SQL check of these semantics.
- UI finding snapshots (ADR 0015) hold raw organization-wide RHACS aggregates for less than 300 seconds from fetch start. Only same-origin SPA reads with an authorized unrestricted scope may reuse them. Apply effective scores, current app data and view policy at request time. Scoped, expired and absent snapshot paths use live queries. Dashboard trend applies its rolling cutoff before per-CVE aggregation. `scan_images_cte` and `scan_findings_cte` share the dual-model fallback with `CVE_ROWS_CTE` for queries that aggregate before deployment fanout.

#### The ACS 4.11 dual image model

Since the 4.11 upgrade, image-keyed rows exist in one of two shapes, never both:

- **v2 model**: `image_cves_v2.imageidv2` / `image_component_v2.imageidv2` -> `images_v2.id` (a UUID), reached from `deployments_containers.image_idv2`.
- **legacy model**: `image_cves_v2.imageid` = sha256 digest, reached from `deployments_containers.image_id`.

**All new scan data goes only to the v2 model.** Legacy rows and the whole `images` table are frozen at the upgrade instant. Joining `ic.imageid = dc.image_id` (the pre-4.11 pattern) reads only that frozen side: it surfaces CVEs that no longer exist and misses everything found since the upgrade.

Correct pattern — build on `CVE_ROWS_CTE` from `backend/app/stackrox/queries/_common.py`, which prefers v2 rows and falls back to legacy rows only for images with no v2 scan data. Alias it as `ic` so `VISIBILITY_HAVING` and existing `ic.*` references keep working:

```sql
WITH cve_rows AS (...)   -- CVE_ROWS_CTE
FROM deployments d
JOIN cve_rows ic ON ic.deployments_id = d.id
LEFT JOIN image_component_v2 comp ON comp.id = ic.componentid
```

The CTE carries `deployments_id`, `image_id`, and `image_name_fullname`, so queries take those from `ic` rather than joining `deployments_containers` themselves. It excludes the bytea `serialized` column; the protobuf queries in `core.py` read that straight from `image_cves_v2`.

Other 4.11 rules:

- `images_v2.scanstats_componentcount > 0` is the canonical probe for "this image has v2 scan data".
- `images_v2.digest` is **not unique** (same digest, different pull specs). Any lookup by digest must pick one row: `ORDER BY (scanstats_componentcount > 0) DESC, lastupdated DESC LIMIT 1`.
- `image_detail.py` queries `images_v2` first and falls back to `images`; `images_v2_layers` mirrors `images_layers`.
- Minimum supported release is **RHACS 5.0.0** (`CVE_ROWS_CTE` selects `ic.origin` from 4.11.6; the threat-signal cache reads the 5.0.0 KEV/ransomware columns). `app/stackrox/schema_check.py` (`REQUIRED_STACKROX_COLUMNS`) makes `/ready` return 503 on an older Central DB; add any StackRox column a query newly depends on there. The probe resolves tables through the search path (`to_regclass`, like the app's unqualified SQL) and is time-bounded including connection acquisition; startup must never block on it.
- Since 4.11.6 Central prunes the legacy side (`images` down to a few rows, `image_cve_edges`/`image_component_edges` empty). Keep the CTE fallback branch anyway.
- `backend/app/stackrox/proto/storage/cve.proto` (+ the `tools/decode-cve-proto` copy) is vendored verbatim from a StackRox tag. Update only via `just update-stackrox-proto <tag>`, never by hand-editing generated `cve_pb2*`/`cve.pb.go`.
- Unused-but-present 4.11 features (currently empty in our cluster): `base_images*` (base-image awareness), `virtual_machine_*`, `image_component_v2.layertype`, `deployments_containers.type`.

### Auth and visibility model

- There is no teams concept in the app.
- Namespace visibility comes from `X-Forwarded-Namespaces`, not from persisted team membership.
- Header format is `namespace:cluster` pairs separated by commas, or `*` for wildcard all-namespace access.
- `DEV_MODE=true` bypasses external auth and syncs the user from `DEV_USER_*` env vars.
- Spoke mode relies on `X-Api-Key` plus forwarded headers from the proxy chain.
- The auth-header-injector namespace cache fails closed after `3 x CACHE_TTL_SECONDS` without a successful refresh (`nsCache.maxAge`): no annotation-based namespaces are forwarded, so revoked annotations never outlive a Kubernetes API outage.
- CVE detail (`GET /cves/{id}`, `/cves/{id}/deployments`) takes the sidebar `cluster`/`namespace` and narrows the user's pairs with `narrow_namespaces` before any StackRox read (`_visible_detail_pairs`); the narrowing never widens visibility.
- CVE comment endpoints (list, add, edit) require CVE visibility via `user_can_access_cve` in `services/cve_access.py` (shared with presence); deleting an own comment stays allowed.
- OIDC JWT mode can also supply namespaces from a JWT claim.
- Cross-cluster visibility: in spoke-proxy auth only, the backend appends namespaces annotated for the user/groups on **peer** clusters of the origin. Peers come only from `CROSS_CLUSTER_ACCESS_SETS` (opt-in, default empty); the origin is the injector-stamped `X-Forwarded-Cluster` (always overwritten by the injector, forwarded by both nginx confs and the MCP `AuthContext`). Peer annotations come from StackRox `namespaces.annotations` via the per-process index in `app/stackrox/namespace_access.py`; the origin cluster always comes from the header. The index fails closed: older than `MAX_STALENESS_SECONDS` or a failed cold load means origin-only, never a 5xx. Normal requests must never query StackRox for this.
- Users can see the same namespace name on several clusters. Never match a namespace by name alone or query with an empty cluster name; badges store exact `scope_namespaces` pairs for partial filters (only wildcard cluster-only badges expand at render time), and legacy namespace-only rows without pairs render zero, never expanded by name (`_badge_scope_pairs` in `routers/badges.py`).

`CurrentUser` behavior:

- `namespaces` is request-scoped data. Each sign-in also writes a `user_namespace_snapshots` row (`services/namespace_snapshot.py`), used **only** to target background notifications (team digest, team CVE alerts), never for access control. Notifications targeted that way must pass `scope=` to `create_notification` so `/notifications` hides them from readers who lost those namespaces; team emails carry counts and links only.
- `is_sec_team` comes from the configured sec-team group.
- `has_all_namespaces` comes from wildcard namespace visibility.
- `can_see_all_namespaces` means `is_sec_team or has_all_namespaces`.

### Identity vs. display name (project-wide convention)

- `username` is the stable identity: globally unique (case-insensitive, `uq_users_username_lower`), the key for `@mention` resolution and audit records. Never render it as the primary name.
- `full_name` (migration `022`, nullable, mutable, non-unique) is synced from the IdP on each sign-in: OIDC `name` then `given_name`+`family_name`; spoke reads the OpenShift User `fullName` via `X-Forwarded-Full-Name` (server-resolved, spoof-stripped); dev uses `DEV_USER_FULL_NAME`. A later login lacking a name never wipes an existing `full_name`.
- `email` is synced like `full_name`: a later login lacking it never overwrites a stored address. In spoke mode auth-header-injector resolves it from the OpenShift Identity `extra.email` (oauth-proxy only knows `<user>@cluster.local`) and omits `X-Forwarded-Email` when unknown; new users without one get the `<user>@spoke.local` placeholder. Every email addressed to a user row must pass `deliverable_address` in `app/mail/service.py`, which rejects placeholders.
- `display_name` = trimmed `full_name` or `username` fallback. It exists as a property on both `User` and `CurrentUser`, and as the SQL `_DISPLAY_NAME` expression in `routers/auth.py` for search/order.
- All user-facing output (masthead, comment/audit/presence authors, `*_by_name` fields, notifications, mail, PDF/Excel) uses `display_name`. Keep the raw `username` in responses too, but only pickers show it (as `@username` secondary text).
- Audit `details` store stable user ids under `*_id` keys (e.g. `assigned_to_id`, `triggered_by_id`); the audit router resolves them to current display names on read. Never store username strings in new audit details.

Access control rules:

- Sec team sees org-wide CVEs, escalations, risk acceptances, and sec-team-only actions.
- Wildcard all-namespace users are still `team_member`; they do not become sec team.
- Wildcard all-namespace users still obey CVSS and EPSS threshold filtering (unless they opt out per request via `ignore_thresholds`, like any user).
- Risk acceptances are visible if namespace scope overlaps or the user is the creator.
- Escalations are namespace-scoped. Stale escalations and warnings are closed per location via `stale_escalation_ids`; empty StackRox location maps skip location cleanup and failed reads skip cleanup entirely.
- Badges are scoped by creator plus optional namespace and cluster.

### Product behavior rules

- The component roll-up (`GET /cves/fixes`, `services/fix_rollup_service.py`) must take its CVE set from `fetch_filtered_cves` so it never diverges from `/cves` visibility; StackRox is only queried to map those CVEs to components. Components holding prioritized CVEs sort first.
- CVSS and EPSS thresholds are conjunctive for non-sec-team visibility.
- Any user can opt out of the global thresholds per request with `ignore_thresholds=true` (frontend: `ignore_thresholds=1` URL param carried in `ScopeParams` by `useScope`). This is a view-only noise filter opt-out; it never widens namespace visibility. Interactive endpoints resolve the floor through `resolve_view_thresholds` in `services/cve_filter_service.py`; background jobs (alerts, digests, escalations, snapshots) and badges keep reading `GlobalSettings` directly.
- Manually prioritized CVEs and CVEs with active risk acceptances bypass threshold filtering.
- CISA KEV / ransomware flags are labels only (ADR 0011): they never bypass the CVSS/EPSS floor; `threshold_bypass_ids` covers only priorities and active risk acceptances. Callers that show the flags opt in with `fetch_filtered_cves(include_kev=True)` (default `False` never reads the cache; the weekly team digest relies on that): the image routes, CVE detail, exports and the dashboard. Capture one snapshot per request and pass it on (`threat_signals=`). No scheduled job (including `cve_snapshot`), notification, digest, alert, subscription, escalation (check, warning, preview) or badge may read the signal cache (`tests/test_threat_signal_policy.py`). `kev_only`/`ransomware_only` AND-filter on `True` only; explicit `cvss_min`/`epss_min` still apply. Nothing is auto-prioritized.
- Image views (`/cves/by-image`, `/cves/by-image/{id}/cves`, `/images/{id}`) take membership from `fetch_filtered_cves` in the same scope (one image: `restrict_namespaces` = its namespaces) and pass it as `allowed_cve_ids`; an empty set returns nothing, never everything. Per-image filters and counts stay in SQL.
- Fixed CVEs appear in `/cves` only with `show_remediated`: a resolved or legacy verified remediation must exist in a visible pair, and StackRox must no longer report the CVE anywhere in the selected scope regardless of thresholds. These rows bypass thresholds and suppression and carry `no_longer_affected=true`.
- Prioritized CVEs must always sort to the top in `/cves`, regardless of selected sort column.
- The dashboard counts the same current CVE set as the default `/cves` list: after suppression it drops CVEs that `compute_remediation_status` classifies as `remediated` (every currently affected pair in the selected scope has a `resolved`, `wont_fix` or legacy `verified` remediation; partial coverage stays) before every CVE stat (total, fixable critical, fix overdue, KEV, ransomware, in remediation), CVE list or ranking. Escalation counts/previews, open RAs, MTTR and the RA pipeline keep their own semantics. All seven chart helpers receive `suppressed | remediated` as `exclude_cve_ids`, which overrides the priority/RA threshold bypass. `cve_history` is the exception: stored `cve_snapshots` rows are never rewritten and snapshot collection does not exclude remediated CVEs (`tests/test_dashboard_cve_list_parity.py`).
- Severity distribution must classify each visible CVE exactly once so the bucket sum matches `stat_total_cves`.
- Dashboard payload includes both `priority_cves` and `high_epss_cves`, plus `fix_first_cves` (ranked actionable list) and `cve_history` (real per-day totals).
- `fix_first_cves` ranks by manual priority, fixability, ransomware, KEV, severity, EPSS, CVE id (`fix_first_key`); `False` and unknown flags share one rank. It always applies the global floor (`resolve_view_thresholds(..., ignore_thresholds=False)` plus `always_show`), even when the request ignores thresholds (`select_fix_first`); `fix_first_excluded` counts the visible CVEs each rule dropped so the UI explains an empty list. `stat_kev_cves`/`stat_ransomware_cves` count the current dashboard CVE set, so they equal the `/cves?kev_only`/`ransomware_only` drilldown totals.
- `stat_open_risk_acceptances` is scoped: sec team sees the global `requested` count; regular users only count RAs they can access (`user_can_access_ra`), so the stat matches the `/risk-acceptances?status=requested` list.
- The `cve_history` trend is sourced from the `cve_snapshots` table, filled by the daily `cve_snapshot` scheduler job (runs in the single `worker` process only). The `'*'`/`'*'` rows are org-wide counts deduplicated across namespaces; per-namespace rows may count a CVE once per namespace. `count_visible` applies CVSS/EPSS thresholds (always-show CVEs bypass), `count_total` does not.
- The opt-in CVE alert summary email (`alert_email_critical` preference category plus the email channel of `priority` and `new_critical_cve`) rides on the daily `team_cve_alerts` diff via the email-only mark reasons `email_critical` / `email_critical_fixable` (emitted independently of `visible`/`prioritized`; `prioritized` and `visible` keys feed its other two conditions). It sends at most one email per user per UTC day (PK of `alert_email_deliveries`, claimed in the diff commit, mail sent after commit, never retried), counts and links only. Each reason group has its own silent baseline sentinel in `BASELINE_MARKS`; every sentinel must stay excluded from stale-mark cleanup. Sec-team/wildcard users get org-wide counts.
- The opt-in notification summary email (`services/notification_summary_service.py`, job 09:15 UTC) covers in-app-only notifications, at most one per user per UTC day (PK of `notification_summary_deliveries`, claimed before sending, never retried), counts and links only. `create_notification` queues a `notification_email_events` row (message key only, no params) in the caller's transaction for keys in `EMAIL_SUMMARY_KEYS` (`notifications/preferences.py`), independent of the in-app setting. A new key also needs a row in `_NOTIFICATION_SUMMARY_ROWS` (`mail/service.py`) and must not already have its own email. Overdue remediations and expiring risk acceptances are live counts at send time, never queued: their in-app paths re-fire daily or dedup on a `Notification` row, which is absent with in-app off. `risk_comment_sec_team` is the sec-team branch of `risk_comment`; the creator branch is emailed directly.
- `mttr_by_severity` is a sec-team-only audit metric; the endpoint returns an empty list for non-sec-team users.
- Suppression rules: component rules are always global; CVE rules have `scope.mode` `all` (default) or `namespace` with `(cluster_name, namespace)` targets. `/cves` and the dashboard hide a CVE when a global CVE rule matches, scoped CVE rules cover every visible location, or a component rule matches a component in the caller's scope (`compute_suppression_sets`). Per-location background work must use `is_location_suppressed`: team alerts directly, escalation check/warning and the upcoming preview through `escalation_candidate_rows` in `services/escalation_rules.py`.

### CVE detail and workflow rules

- Component paths come from `get_cve_component_placements`; `cves_at_location` is only meaningful for non-OS sources. Source codes follow StackRox SourceType at the vendored tag via `component_source.py`.
- CVE payloads expose both `first_seen` and `published_on`.
- The detail timeline includes a dedicated `Veroeffentlicht` step sourced from `published_on`.
- CVE detail includes Red Hat and NVD links for each CVE ID.
- `contact_emails` in CVE detail should be deduplicated and include `DEFAULT_ESCALATION_EMAIL` as fallback when the user can see all namespaces.
- For users without all-namespace visibility, CVE detail only reports risk acceptances they can access (`user_can_access_ra`) and escalations in their visible (narrowed) pairs, whether or not the CVE still affects them.
- Revisit after the fix: when StackRox no longer reports the CVE in the visible (narrowed) scope, CVE detail still answers if the user can see a remediation for it (`services/cve_access.py`, shared with presence and My Comments), flagged `no_longer_affected`. Then only CVE-level facts are read org-wide (`get_cve_facts` on `image_cves_v2` with `feed_score` overrides, plus the protobuf text); every location-scoped read is skipped, and RAs/escalations are limited to what the user can access.

### Comment mention rules

- Comments store both a legacy `message` (`@[username]` text) and a nullable JSONB `content_segments` (ordered text/mention segments; mentions carry `user_id` + a username snapshot). Create/update accept exactly one of `message` (legacy, case-insensitive resolution via `notify_mentions`) or structured `content` (resolved by `user_id` via `notify_mention_users`, unknown ids rejected). Migration `022` backfills existing messages. Responses add enriched `content` (mention segments include current `display_name`) alongside `message`.
- CVE, escalation-contact, and risk-acceptance comments resolve `@[username]` mentions case-insensitively via `notify_mentions` in `backend/app/notifications/service.py`.
- `notify_mentions` excludes the author, unknown usernames, and duplicates; it returns a `MentionResult` (`recipient_ids` + immutable `MentionEmailJob`s). It creates in-app notification rows inside the caller's comment transaction and must not commit.
- More than `MAX_MENTION_RECIPIENTS` (20) distinct non-self recipients in a single comment raises `ApiError(400, "too_many_mentions")` (checked against the full current message, not the edit delta).
- On edits, pass `previous_message`; only mentions absent from the previous text are notified. Case-only or unrelated edits notify nobody; remove-then-re-add notifies again.
- Mention emails are best-effort and mandatory (no opt-out). The comment endpoint commits first, then schedules **one** FastAPI `BackgroundTasks` job (`mail_svc.send_mention_emails`) that isolates per-recipient SMTP failures. Jobs carry only primitives, never the session or ORM objects.
- Addresses are validated with `email-validator` (syntax only, no DNS). Invalid/placeholder addresses get the in-app notification only, with a structured warning.
- The `mention.html` template contains author, workflow context, and the anchored `APP_BASE_URL` link, but **never the comment text** (recipient namespace access is unverifiable at send time).
- Risk-acceptance overlap: when a sec-team comment mentions the RA creator, pass the mentioned IDs as `exclude_user_ids` to `notify_risk_comment` and suppress the creator's `send_risk_comment_email`, so the creator is not notified twice.
- Usernames are globally unique regardless of case, enforced by the `uq_users_username_lower` unique index on `lower(username)` (migration `021`). Auth sync (`_assert_username_available` in `auth/middleware.py`) raises `ApiError(409, "username_conflict")` on collision; the migration aborts if pre-existing duplicates exist.
- Transactional email links use canonical frontend routes under `APP_BASE_URL`: `/risk-acceptances/...` and `/escalations` (not the old German `/risikoakzeptanzen`/`/eskalationen`).

### CVE subscription rules

- Users follow single CVEs (`cve_subscriptions`, migration `027`); logic lives in `services/cve_subscription_service.py`. Subscribe requires the CVE to affect a deployment the user sees (same rule as CVE detail, no thresholds); unsubscribe is always allowed. Max 500 per user.
- Two emitters, both writing a `cve_subscription_events` row plus a `create_notification(..., scope=...)` of type `cve_subscription`: `broadcast_subscription_event` (app events: CVE comment, priority, RA create/review/delete/import/expiry, remediation create/status/auto-resolve, escalation) runs inside the caller's transaction and never commits; the hourly `cve_subscription_diff` worker job emits recipient-specific events only. Never route diff events through the broadcast path.
- Every subscription notification carries `scope` pairs describing the event (RA target pairs, the remediation/escalation pair, or `get_namespaces_with_cve` for CVE-wide events). Params never carry namespace names, image names, versions, or per-location counts; `{namespaces}` is rendered on read from the reader's visible scope.
- Broadcast excludes the actor and anyone already notified for the same action (mentioned users, RA creator on review, remediation creator/assignee). A StackRox failure while resolving scope skips the fan-out; it must never fail the caller's request.
- Diff state (`cve_subscriptions.state`, versioned) is baselined on subscribe and never NULL. It is pair-keyed: pairs entering or leaving the subscriber's scope (snapshot pairs, or `*` for org-wide) are absorbed silently; only pairs in both old and new state, or new pairs inside an unchanged scope, produce events. Images are identified by `image_name_fullname` without the `@sha256:` digest pin (`image_identity`), fixability by component name (never `MAX(fixedby)`). `epss_anchor` is the last notified EPSS and moves only when a `scores_changed` event fires (EPSS alone triggers on drift >= `EPSS_NOTIFY_DELTA` or a crossing of the global EPSS threshold).
- `subscribed_only` on `/cves`, `/cves/fixes` and exports filters after thresholds; subscriptions are not always-show CVEs.
- The daily subscription summary email (`cve_subscription` email channel, default off) is counts and one link only, capped by the `cve_subscription_email_deliveries` PK (user, UTC day), claimed before sending, never retried.

### Risk acceptance rules

- Risk acceptance creation is CVE-contextual only.
- Single-namespace scopes (mode `namespace`/`image`/`deployment` resolving to one `(cluster, namespace)`) auto-approve on create/update; `mode=all` or scopes spanning multiple namespaces require sec-team review. See `is_single_team_scope` in `backend/app/services/risk_acceptance_service.py`. Auto-approval is recorded with a `risk_acceptance_auto_approved` audit action.
- `/risk-acceptances` is a list and review surface, not a standalone create form.
- `risk_acceptances.scope` uses:
  - `mode`: `all | namespace | image | deployment`
  - `targets`: `{ cluster_name, namespace, image_name?, deployment_id? }[]`
- Scope targets must be validated against real affected deployments for that CVE in the user's visible namespaces.
- Active acceptances are unique by `(cve_id, scope_key)` where `scope_key` is a deterministic hash of normalized scope.
- Excel import groups rows by `(cve_id, justification)`, previews by default, and creates records only with `confirm=true`.
- Review-needed emails go to persisted `User.role=sec_team` users (never wildcard members) whose `risk_acceptance` email preference is on (bulk `users_wanting`, catalog defaults): one per record saved as `requested` by `POST`/`PUT` (auto-approved stays silent), and one summary per confirmed import counting new `requested` records. Jobs (`RiskReviewEmailJob`, primitives only) are built before commit and `mail_svc.send_risk_review_emails` is scheduled as one `BackgroundTasks` job only after a successful commit. No in-app row, no retry; never include justification or namespaces.

### Remediation rules

- Remediations are namespace-scoped and unique on `(cve_id, namespace, cluster_name)`.
- Status values: `open | in_progress | resolved | wont_fix` (`verified` retained for legacy records only).
- Expected path is `open -> in_progress -> resolved`. `resolved` is terminal (reopen to `in_progress` only).
- Remediations are single-team daily ops; the owning team self-resolves and the sec team audits (no verification gate). Sec-team remediation notifications were removed; they consume the audit log and weekly digest instead.
- `wont_fix` requires a reason, stored in `wont_fix_reason` and never in `notes`. Reopening clears it (the audit log keeps it) and leaves `notes` unchanged.
- Auto-resolution runs when StackRox no longer reports the CVE in that namespace. It never touches `notes`, leaves `resolved_by` NULL (exposed as `auto_resolved`), and writes a `remediation_auto_resolved` audit entry.
- `assigned_to`, `target_date`, and `notes` are editable only while the current or requested status is `open`/`in_progress` (`services/remediation_service.py`). In `PATCH`, an omitted field stays unchanged and an explicit `null` clears it (`model_fields_set`). Only a changed target date is checked against today, so an overdue item can still get a notes edit. A date change notifies creator and assignee.

### CVE alias rules

- Aliases (`cve_aliases`, `services/cve_alias_service.py`) are organization-wide names. CVE-bearing product responses carry an `aliases` list, filled via `enrich_aliases`/`load_aliases` only after the endpoint's own record-level visibility checks. Audit records and export document formats do not need aliases.
- CVE `search` matches IDs and aliases through the shared helpers: `matches_cve_search` for Python filtering, `matching_alias_cve_ids` passed as `alias_cve_ids` for SQL. Alias-derived CVE IDs are only ANDed into already scoped filters and must never widen the authorized scope.
- Only `require_sec_team` grants alias edits; wildcard all-namespace users cannot edit. Normalization and validation live in `normalize_aliases` (service, `ApiError` codes), not in the request schema.

### Badge URL rule

- Badge responses return relative paths by default.
- When `BADGE_BASE_URL` is set, API responses must return fully qualified badge URLs so external consumers can use the unauthenticated API route directly.

## Frontend Rules

- Always use `getErrorMessage(error)` from `frontend/src/utils/errors.ts` for user-visible errors.
- Do not use `(error as Error).message` directly in UI code.
- Keep route-level components in `frontend/src/pages/`.
- `bun run lint` runs `tsc -b` (the root `tsconfig.json` only has project references, so a bare `tsc --noEmit` checks nothing).
- Shared API requests should go through `frontend/src/api/client.ts`.
- `App.tsx` wraps all routes in the ACS activity console drawer (`components/activity/ActivityConsole.tsx`), so pages scroll inside its `.pf-v6-c-drawer__content`, not `.pf-v6-c-page__main`. Code that measures or sets page scroll must use that container.
- Every fetch path must run the session-expiry check from `frontend/src/utils/sessionExpiry.ts`.
- In-app links and `navigate()` targets into CVE, image, dashboard, or list views must go through `useScopedLink()` / `buildScopedTo` from `frontend/src/hooks/useScope.ts`, so the sidebar scope (`cluster`, `ns`) and `ignore_thresholds` survive navigation. Params already in the target win (drilldowns override the sidebar scope). The CVE list reads its namespace filter from `ns`, not `namespace`.
- Keep translations aligned in `frontend/src/i18n/de.json` and `frontend/src/i18n/en.json`.
- The UI is German-first, but English translations also exist.
- Release notes for the sidebar "What's new?" modal live in `frontend/src/releases/releases.de.json` and `releases.en.json`: user-facing plain text (formal "Sie" in German), newest first, identical versions/dates/item ids/kinds in both files (`releaseNotes.test.ts`, which also requires an entry for the `package.json` version). `just release` refuses to tag without one. Notes newer than the running version are hidden (`visibleReleases`).
- In-app FAQ content lives in `frontend/src/faq/faq.de.json` and `faq.en.json` (plain-text paragraphs only, formal "Sie" in German like the rest of the UI). Category and entry ids must stay identical in both files (`faqContent.test.ts`). Only state rules that this file or the docs back up.

Example:

```tsx
import { getErrorMessage } from '../utils/errors'

<Alert variant="danger" title={`Fehler: ${getErrorMessage(error)}`} />
```

## PatternFly 6 Constraints

- `PageSectionVariants` supports `default` and `secondary`, not `light`
- `Button` small size uses `size="sm"`, not `isSmall`
- `Label` color values: `blue | teal | green | orange | purple | red | orangered | grey | yellow` (no `gold`)
- Base CSS import is `@patternfly/react-core/dist/styles/base.css`
- Masthead dropdowns with light backgrounds must set an explicit text color
- Do not force `color: inherit` on `NavItem` links; it can break readable sidebar colors
- Keep sidebar colors mode-aware so both dark and light theme remain readable

## Backend Rules

- User-visible API errors must use `ApiError(status, "code")` from `backend/app/i18n.py`, never `HTTPException` with a hardcoded German string. Add the `code` with `de` + `en` text to the `MESSAGES` catalog in `app/i18n.py`. `LanguageMiddleware` resolves the language from the request `Accept-Language` header (sent by `frontend/src/api/client.ts`), defaulting to German. `exports.py` keeps its own `lang`-query bilingual catalog.
- Keep StackRox SQL centralized in the `backend/app/stackrox/queries/` package.
- In-app notifications are created with `create_notification(session, user_id, type, message_key, params, link, scope=None)`; it returns `None` when the user disabled the type's category (`notifications/preferences.py`, the single catalog of categories, channels, and defaults; mentions are mandatory). Emails to users must check `preferences.wants(..., "email")`. Add each `message_key` with `de` + `en` title/message to `NOTIFICATION_MESSAGES` in `backend/app/notifications/messages.py`; never pass finished German strings. `params` must be JSON primitives. `/notifications` renders them in the request language; the stored German `title`/`message` is only the fallback for legacy rows (pre-migration `023`).
- Keep routers thin; move multi-step business rules into `backend/app/services/` when the logic is not purely request mapping.
- Scheduler startup and initial escalation check happen in the FastAPI lifespan.
- Dev-only routes are registered only when `DEV_MODE=true`.
- Alembic should resolve DB config through `app.config.settings.effective_app_db_url`, not a separate hardcoded fallback.
- The mcp-server sidecar must stay stateless (`stateless_http=True` in `HTTP_TRANSPORT_OPTIONS`, passed to `mcp.run()` in `mcp-server/mcp_server/server.py`): frontend pods run multiple replicas behind a Service without session affinity, so in-memory MCP sessions break when requests switch pods.
- mcp-server uses mcp v2 (`MCPServer`). `HTTP_TRANSPORT_OPTIONS` must keep `host="0.0.0.0"`: v2 defaults to `127.0.0.1`, which binds loopback only and auto-enables DNS-rebinding 421s. Tool errors meant for the LLM must be `ToolError` subclasses (`BackendError` is one); v2 masks the text of any other exception. Backend transport failures are logged at WARNING before being wrapped in a generic `ToolError`. `tests/test_mcp_http_integration.py` is the only check that proves forwarded-header identity end to end (the dev backend runs `DEV_MODE=true` and ignores those headers).

## Docs Rules

- Docs use MkDocs Material and are part of the expected verification surface.
- Keep docs styling centralized in `docs/stylesheets/extra.css`.
- Preserve the existing documentation structure instead of scattering one-off style overrides.

## Deployment Rules

- Helm is the single supported deployment method.
- Use the chart in `deploy/helm/rhacs-manager/` for both hub and spoke mode.
- Hub deployment requires the `central-db-password` secret in the `rhacs-manager` namespace.
- Hub frontend uses the same multi-container frontend pod pattern as spoke mode.
- In the frontend pod only oauth-proxy authenticates; nginx (8080, attaches the spoke API key), auth-header-injector (8081) and MCP (8001) trust `X-Forwarded-*` headers. `templates/frontend-networkpolicy.yaml` (`frontendNetworkPolicy.enabled`, default on) limits ingress to the oauth-proxy ports. Any new pod port must stay behind oauth-proxy or get its own auth; never add it to that policy unauthenticated.
- Backend images are built with `uv` and rely on `[tool.uv] package = false`.
- `values.schema.json` is auto-generated by `helm-schema` from `values.yaml` annotations. Never edit it manually — regenerate it instead.
- Business KPIs (ADR 0012) carry namespace labels and live only in `BUSINESS_REGISTRY` (`app/metrics.py`), served on the worker's separate `metrics` port (`worker.metrics.port`). Never register them in the default registry behind the unauthenticated API-port `/metrics`. That port's only access control is `templates/worker-metrics-networkpolicy.yaml`, rendered whenever the port exists. KPI queries live in `services/business_metrics.py`, recomputed by the `business_metrics` worker job; labels stay cluster/namespace plus bounded categories, never user names, CVE IDs or image names. Business location labels are named `affected_cluster`/`affected_namespace`: never reuse names the scraper or federation attaches (`namespace`, `cluster`, `job`, `instance`, `pod`, ..., see `RESERVED_LABEL_NAMES`; `MetricSpec` rejects them), otherwise the operator renames ours to `exported_*`. `rhacs_manager_escalations` counts cases via `current_escalations()` in `services/escalation_workspace.py`, the same case definition as the workspace queue and dashboard. MTTR math is shared with the dashboard via `services/mttr_service.py`.
- The scheduler (APScheduler cron jobs in `backend/app/tasks/scheduler.py`) must run in exactly one process. The single-replica `worker` deployment is the sole scheduler: it forces `SCHEDULER_ENABLED=true` in its own `env:` block. The multi-replica `backend` deployment must keep an explicit `SCHEDULER_ENABLED=false` in its own `env:` block (overrides the shared backend Secret via `envFrom`). There is no leader election, so any backend replica running the scheduler causes duplicate cron emails. Do not raise `worker.replicaCount` above 1, and do not rely on the Secret value alone to keep the backend's scheduler off.

## Release and CI Notes

- Tag pushes (`v*`) create GitHub releases and publish images and Helm artifacts.
- CI includes Trivy image scans for backend, spoke frontend, and auth-header-injector.
- Keep release workflow changes conservative; the release pipeline is tightly coupled to image naming and tag formats.
- Every user-relevant change (anything users see or do differently in the UI, API, exports, emails, or notifications) adds a German and an English item to the next unreleased version in `releases.de.json`/`releases.en.json` in the same change. Purely internal changes (refactoring, tests, CI, docs, agent instructions) need no item; the hand-off report states the classification and why.
- The next version is derived from the last published release (newest `v*` tag) by the highest level any included change requires: bug fix = patch, new functionality = minor, incompatible change = major from 1.0 and minor before 1.0. Lower parts reset to 0 (`0.51.0` plus a feature is `0.52.0`, `1.4.2` plus an incompatible change is `2.0.0`). The item `kind` alone never decides the level. Re-check the level whenever an item is added.
- Published entries are never edited. If the required level rises, rename the unreleased entry's version in both files together. `frontend/package.json` and `Chart.yaml` versions change only through `just release` (checklist in `docs/development.md` "Releasing").

## Verification Before Hand-off

Run the narrowest commands that still prove the change:

```bash
just test
just lint
just build-frontend
just docs-build
```

If the change only touches docs, at minimum run `just docs-build`. If the change touches frontend or backend behavior, run the relevant checks plus the docs build.
