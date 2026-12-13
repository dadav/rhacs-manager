# Development

## Prerequisites

- Python 3.12+ with [uv](https://docs.astral.sh/uv/)
- Bun 1.3+ for frontend package management
- PostgreSQL with:
  - `rhacs_manager` (application DB, read-write)
  - `central_active` (StackRox DB, read-only)
- [just](https://github.com/casey/just) (recommended)

## Local Setup

```bash
git clone <repo-url> rhacs-manager
cd rhacs-manager

just install
# or manually:
uv --directory backend sync
cd frontend && bun install
```

### Create App Database

```sql
CREATE DATABASE rhacs_manager;
```

Run migrations:

```bash
just migrate

# or manually:
APP_DB_URL="postgresql+asyncpg://postgres@localhost/rhacs_manager" \
  uv --directory backend run alembic upgrade head
```

### Start Development

`just dev` starts backend (`:8000`) and frontend (`:5173`) with hot reload.

=== "Security Team Session"

    ```bash
    just dev
    # same as: just dev sec
    ```

=== "Team Member Session"

    ```bash
    just dev user
    just dev user payments:cluster-a
    just dev user payments:cluster-a inventory:cluster-a
    just dev user '*'
    ```

In user mode, namespace scopes are translated into `DEV_USER_NAMESPACES`. Use `*` to simulate a non-sec-team user who can see all namespaces.

### Verify Changes

```bash
just check

# individual commands:
just test           # backend tests
just lint           # frontend lint + backend ruff
just build-frontend # frontend type-check + build
```

!!! warning
    Backend tests and frontend build must pass before merging.

### Local Docs Preview

```bash
just docs
# build static output:
just docs-build
```

## Justfile Commands

The project uses [just](https://github.com/casey/just) as a command runner. All commands are defined in the root `justfile`.

| Command | Description |
|---------|-------------|
| `just dev` | Start backend + frontend (sec_team user) |
| `just dev user` | Start backend + frontend (team_member user) |
| `just dev user <ns:cluster> [ns:cluster...]` | Start backend + frontend (team_member user) scoped to one or more namespaces |
| `just dev user '*'` | Start backend + frontend (team_member user) with wildcard all-namespace visibility |
| `just dev-backend` | Start only the backend (sec_team user) |
| `just dev-backend user` | Start only the backend (team_member user) |
| `just dev-backend user <ns:cluster> [ns:cluster...]` | Start only the backend (team_member user) scoped to one or more namespaces |
| `just dev-backend user '*'` | Start only the backend (team_member user) with wildcard all-namespace visibility |
| `just dev-frontend` | Start only the frontend dev server |
| `just test` | Run backend tests (`uv run pytest`) |
| `just lint` | Run frontend linter (`tsc -b` + eslint) and backend `ruff check` |
| `just build-frontend` | TypeScript check + Vite build |
| `just check` | Run all checks (backend tests, frontend tests, lint, frontend build, docs build) |
| `just install` | Install all dependencies (backend + frontend) |
| `just migrate` | Run Alembic migrations |
| `just migrate-new "message"` | Create a new Alembic migration |
| `just migrate-status` | Show current migration status |
| `just build-backend-image` | Build backend container image |
| `just build-frontend-image` | Build frontend hub container image |

## Dev Server Sessions

The `just dev` command accepts a session argument that configures the mock user:

| Session | Role | User ID | Name |
|---------|------|---------|------|
| `sec` (default) | `sec_team` | `dev-sec-1` | Dev Security User |
| `user` | `team_member` | `dev-user-1` | Dev Team User |

The backend starts on port 8000 and the frontend on port 5173. Alembic migrations run automatically before the backend starts. Both processes run with hot reload.

For `user` sessions, you can pass one or multiple namespace scopes in `namespace:cluster` format:

```bash
just dev user payments:cluster-a
just dev user payments:cluster-a inventory:cluster-a platform:cluster-b
just dev user '*'
just dev-backend user payments:cluster-a inventory:cluster-a
```

These arguments are translated to `DEV_USER_NAMESPACES` as a comma-separated list, or to `*` for wildcard all-namespace access.

## Code Structure

### Backend

```
backend/app/
  main.py              # FastAPI app, lifespan, router registration
  config.py            # Pydantic Settings (env vars)
  database.py          # Dual engine setup (app_engine + stackrox_engine)
  deps.py              # FastAPI dependency injection (DB sessions)
  auth/
    middleware.py       # Auth: dev mode -> spoke proxy -> OIDC JWT
    group_mapping.py    # Spoke: Keycloak groups -> role (sec_team check)
  routers/             # One module per API domain
    auth.py            # GET /api/auth/me
    cves.py            # CVE listing, detail, comments, deployments
    dashboard.py       # Dashboard + sec dashboard
    risk_acceptances.py # Risk acceptance CRUD + review workflow
    priorities.py      # CVE prioritization (sec team)
    escalations.py     # Escalation listing
    notifications.py   # In-app notifications
    badges.py          # SVG badge management
    settings.py        # Global settings (thresholds, escalation rules)
    audit.py           # Audit log listing
    namespaces.py      # Namespace listing
  models/              # SQLAlchemy ORM models
    user.py            # User, UserRole enum
    risk_acceptance.py # RiskAcceptance, RiskAcceptanceComment, RiskStatus enum
    cve_priority.py    # CvePriority, PriorityLevel enum
    cve_comment.py     # CveComment
    global_settings.py # GlobalSettings (thresholds, escalation rules)
    escalation.py      # Escalation
    notification.py    # Notification
    badge.py           # BadgeToken
    audit_log.py       # AuditLog
  schemas/             # Pydantic request/response models
  stackrox/
    queries.py         # All StackRox DB queries (read-only)
  services/
    audit_service.py   # log_action() helper
  mail/
    service.py         # SMTP email sending
  notifications/
    service.py         # In-app notification creation
  tasks/
    scheduler.py       # APScheduler: escalation check, weekly digest
  badges/
    generator.py       # Pure Python SVG badge generation
```

### Frontend

```
frontend/src/
  main.tsx             # React entry point
  App.tsx              # Router, QueryClient, i18n setup
  api/
    client.ts          # Base fetch wrapper (getErrorMessage for errors)
  pages/               # One component per route
  components/          # Reusable UI components
  utils/
    errors.ts          # getErrorMessage() - handles all error shapes
  i18n/                # German translations (react-i18next)
```

## StackRox Query Pattern

All StackRox queries are centralized in `backend/app/stackrox/queries/`. CVE data always
comes from `image_cves_v2`, but since ACS 4.11 it must be reached through the shared
`CVE_ROWS_CTE` fragment in `_common.py` rather than joined directly on `imageid`:

```sql
WITH cve_rows AS (...)   -- CVE_ROWS_CTE from _common.py
FROM deployments d
JOIN cve_rows ic ON ic.deployments_id = d.id
LEFT JOIN image_component_v2 comp ON comp.id = ic.componentid
```

The CTE resolves the ACS 4.11 dual image model: it prefers v2-model rows
(`imageidv2` -> `images_v2.id`) and falls back to the frozen legacy rows
(`imageid` = sha digest) only for images with no v2 scan data. Joining
`ic.imageid = dc.image_id` directly reads stale, pre-upgrade data. See
[Architecture](architecture.md#the-acs-411-dual-image-model) for the details.

Key fields on `image_cves_v2` (all carried through `cve_rows`):

- `ic.cvebaseinfo_cve` -- CVE ID
- `ic.severity` -- severity assigned by the row's vulnerability feed (0-4; Red Hat classification for Red Hat content, OSV/Debian/Ubuntu/... ratings otherwise; independent of CVSS)
- `ic.cvss` -- CVSS score from the row's vulnerability feed; NVD's score is in `ic.nvdcvss` and often differs
- `ic.origin` -- vulnerability feed that produced the row (StackRox `VulnOrigin`: 0 other, 1 OSV, 2 Alpine, 3 Amazon, 4 Debian, 5 Oracle, 6 Photon, 7 Red Hat, 8 SUSE, 9 Ubuntu; ACS 4.11.6+, NULL for rows scanned before 4.11.6). Map codes with `app/stackrox/vuln_origin.py`.
- `ic.cvebaseinfo_epss_epssprobability` -- EPSS probability
- `ic.impactscore` -- impact score
- `ic.firstimageoccurrence` -- first seen date
- `ic.cvebaseinfo_publishedon` -- published date
- `ic.isfixable` -- whether a fix is available
- `ic.fixedby` -- fix version

!!! warning "Grouping"
    Always group by `ic.cvebaseinfo_cve` (CVE ID), not by `ic.id`. Grouping by `ic.id` creates duplicate rows per CVE.

!!! note "One CVE, several feeds"
    The same CVE can be reported by several feeds (for example Red Hat and OSV) with different severities and CVSS scores. CVE-level fields take `MAX` across feeds; the CVE detail endpoint also returns the per-feed values (`origin_ratings`).

!!! warning "Scores come from the effective-score map"
    `CVE_ROWS_CTE` replaces `severity`, `cvss`, and `cvebaseinfo_epss_epssprobability` with scope-independent values from `app/stackrox/effective_scores.py` (freshest scan per CVE, feed, and component). Every query that interpolates `CVE_ROWS_CTE` or `EFFECTIVE_SCORES_CTE` must bind `**await effective_score_params()`; `tests/test_effective_scores_binding.py` enforces this. Do not aggregate the raw `image_cves_v2` score columns for user-facing values. `tests/test_effective_scores_pg.py` runs the queries against a real PostgreSQL (`STACKROX_TEST_DB_URL`, default the local dev app DB, inside a rolled-back transaction) and is skipped when none is reachable.

### Updating the vendored StackRox proto

`backend/app/stackrox/proto/storage/cve.proto` (used to decode `image_cves_v2.serialized`) and its copy in `tools/decode-cve-proto/` are vendored verbatim from a StackRox release tag. To move to a new release:

```bash
just update-stackrox-proto 4.11.6
```

The recipe needs `protoc` and `protoc-gen-go`. If the generated `cve_pb2.py` demands a newer protobuf runtime, raise the `protobuf` floor in `backend/pyproject.toml`.

### StackRox schema requirements

`app/stackrox/schema_check.py` lists the StackRox columns the queries depend on (`REQUIRED_STACKROX_COLUMNS`). `/ready` reports any that are missing. When a query starts using a column from a newer ACS release, add it there.

The probe resolves each table through the connection's `search_path` with `to_regclass`, the same way the app's unqualified queries do, so a non-default `search_path` does not cause false alarms. Connection acquisition and the query share one time budget (5 s at startup, 3 s in `/ready`). A stalled or unreachable database at startup is logged and startup continues; `/ready` then reports the state.

### UI snapshot warmup

The API lifespan starts `app.stackrox.ui_snapshots.run_ui_snapshot_refresh_loop()` in each Helm API replica and in dev mode. The dedicated scheduler worker skips the UI refresh. Each dataset is refreshed after 180 seconds and expires at 300 seconds from fetch start. Loads use one Central session at a time and retry failures after 60 seconds. Missing or expired datasets use live reads.

An in-process ASGI harness can call `await app.stackrox.ui_snapshots.refresh_ui_snapshots()` to warm the due CVE, dashboard location, dashboard trend, image and component snapshots without starting the lifespan. The call coalesces with any running load and respects the retry cooldown. It returns after the pass, even if an individual dataset failed. Use `get_snapshot(name)` and the module's dataset constants to check freshness. Effective scores and threat signals have independent warmup and failure behavior.

Snapshot reads require an authorized organization-wide scope and the browser fetch headers `Sec-Fetch-Site: same-origin`, `Sec-Fetch-Mode: cors` and `Sec-Fetch-Dest: empty`. The grouped routes reuse snapshots for unfiltered views. Component page details and location-based sorting still query Central. Every request applies current application rules and data. Access to these snapshots is local to the API process.

From `backend/`, run `uv run python -m scripts.benchmark_ui --compare` against **static local development databases**. This read-only ASGI benchmark reports five-run medians without UI snapshots, with warm snapshots and with all four requests in parallel. Scores and threat signals are warmed independently. `--compare` checks the four JSON responses against live reads. Use `--mode cached` to skip the slow cold series. The benchmark does not include network latency or browser rendering.

Size each API process for the dataset, concurrent requests, and concurrent old and new snapshots during refresh. Check Linux `VmHWM` and container memory at representative load before rollout. The benchmark's live comparison can require more memory than the cached series alone.

## Frontend Error Handling

Always use `getErrorMessage(error)` from `frontend/src/utils/errors.ts` for user-visible errors:

```tsx
import { getErrorMessage } from '../utils/errors';

// Correct
<Alert variant="danger" title={`Fehler: ${getErrorMessage(error)}`} />

// Wrong -- never do this
<Alert variant="danger" title={`Fehler: ${(error as Error).message}`} />
```

The function handles all error shapes: `Error` instances, `{message}`, `{detail: string}`, `{detail: [...]}`, arrays.

## Testing

### Backend Tests

```bash
just test
# or: uv --directory backend run pytest
```

5 tests covering core functionality. All must pass before merging.

### Frontend Verification

```bash
just build-frontend
# or: cd frontend && bun run build
```

TypeScript type checking and Vite build must complete without errors.

## Database Migrations

Create a new migration after modifying models:

```bash
just migrate-new "add widget table"
```

This auto-generates a migration file in `backend/alembic/versions/`. Review the generated migration before applying.

Apply migrations:

```bash
just migrate
```

!!! tip
    Migrations run automatically when starting the dev server with `just dev`.

## Updating Dependencies

Routine dependency updates are handled automatically by [Renovate](https://docs.renovatebot.com/), which opens pull requests on early Mondays. The sections below cover how to update dependencies manually when needed.

### Backend (Python / uv)

Dependencies are declared in `backend/pyproject.toml` and pinned in `backend/uv.lock`.

```bash
# Update all dependencies to their latest allowed versions
uv --directory backend lock --upgrade
uv --directory backend sync

# Update a single package
uv --directory backend lock --upgrade-package fastapi
uv --directory backend sync

# Add a new dependency
uv --directory backend add somepackage

# Add a new dev dependency
uv --directory backend add --group dev somepkg
```

After updating, run `just test` to verify nothing broke.

### Frontend (TypeScript / bun)

Dependencies are declared in `frontend/package.json` and pinned in `frontend/bun.lock`.

```bash
cd frontend

# Update all dependencies to their latest allowed versions
bun update

# Update a single package
bun update @patternfly/react-core

# Add a new dependency
bun add somepackage

# Add a new dev dependency
bun add --dev somepackage
```

After updating, run `just build-frontend` and `just lint` to verify nothing broke.

### Auth Header Injector (Go)

Dependencies are declared in `auth-header-injector/go.mod` and pinned in `auth-header-injector/go.sum`.

```bash
cd auth-header-injector

# Update all dependencies to their latest versions
go get -u ./...
go mod tidy

# Update a single dependency
go get -u k8s.io/client-go
go mod tidy
```

After updating, verify the build with:

```bash
go build -o /dev/null .
```

## Releasing

Every release needs user-facing notes for the in-app **What's new?** modal in `frontend/src/releases/releases.de.json` and `releases.en.json` (newest first, plain text, identical version, date, item ids and kinds in both files).

1. Assess every change since the last published release (newest `v*` tag) for user relevance. A change is user-relevant when users see or do something differently in the UI, API, exports, emails, or notifications. Purely internal changes (refactoring, tests, CI, docs, agent instructions) need no item.
2. Add one item per user-relevant change to the unreleased entry in both files, in the same change as the code. Create the entry if none exists. Keep the existing format: plain text, formal "Sie" in German, matching item ids and kinds.
3. Check the version of the unreleased entry against all included changes (see [Versioning](#versioning)). If a later change requires a higher level, rename the version in both files together.
4. Run `cd frontend && bun run test` (validates both files).
5. Commit the notes; `just release` refuses a dirty working tree.
6. Run `just release vX.Y.Z`. It refuses to tag a version without notes in both files. It also updates `frontend/package.json` and `Chart.yaml`; never bump those by hand.
7. Push the release commit and the tag.

Notes for a version newer than the running build are hidden, so committing them on `main` before the release is safe. Entries of published versions are never edited.

### Versioning

The next version starts from the last published release. Each included change requires a level, and the highest one wins:

| Change | Before 1.0 | From 1.0 |
| --- | --- | --- |
| Bug fix only | patch | patch |
| New functionality | minor | minor |
| Incompatible change | minor | major |

Lower parts reset to 0. Examples from `0.51.0`: fixes only give `0.51.1`; fixes plus one feature give `0.52.0`; an incompatible change also gives `0.52.0`. From `1.4.2`, an incompatible change gives `2.0.0`. Internal-only changes do not raise the level on their own.

The item `kind` (`feature`, `improvement`, `fix`, `security`) describes the item for readers and never decides the level by itself: an `improvement` or `security` item can be a patch or a minor change depending on what it changes.

## Task Planning

Open work is tracked in `todo.md` at the repository root; plans for larger tasks live in `plans/`. Both are git-ignored local working files and are not published with the repository.

- Split larger tasks into small, separately verifiable subtasks in `todo.md`.
- Store a plan as `plans/<descriptive-name>.md` and reference it from its todo item. Small tasks need no plan.
- Mark an item done only after its checks pass, and keep open questions and follow-up tasks visible in `todo.md`.

The detailed rules for coding agents are in [`CLAUDE.md`](https://github.com/dadav/rhacs-manager/blob/main/CLAUDE.md) (section "Task Planning").

## PatternFly 6 Notes

When working with the frontend, keep these PatternFly 6 constraints in mind:

- `PageSectionVariants` only has `default` and `secondary` (no `light`)
- `Label` color prop accepts: `blue`, `teal`, `green`, `orange`, `purple`, `red`, `orangered`, `grey`, `yellow` (no `gold`)
- CSS import: `@patternfly/react-core/dist/styles/base.css`
