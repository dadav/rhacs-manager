# 0003. Separate application state from StackRox data

- Recorded: 2026-12-04
- Retrospective: yes
- Original decision date: unknown
- Supersedes: None

## Status

Accepted

## Context

The app needs StackRox vulnerability data (images, components, CVEs, deployments, namespaces) and also owns its own workflow state: users, risk acceptances, remediations, priorities, escalations, comments, notifications, settings, and history snapshots. The StackRox Central database belongs to StackRox, its schema changes between releases, and it must keep serving StackRox itself.

Alternatives as assessed at recording:

- Using the StackRox REST or GraphQL API instead of SQL: avoids direct schema coupling, but the app's aggregations across images, components, and namespaces rely on SQL joins and grouping.
- Replicating the Central database into the app database: removes load and schema coupling at query time, but adds a full sync pipeline and its staleness.
- Storing app state inside the Central database: mixes ownership, and app tables there would risk conflicts with StackRox upgrades and maintenance.

## Decision

- The app uses two PostgreSQL databases with separate engines and session factories.
- The **app database** is owned by RHACS Manager, read-write, and its schema is managed only through Alembic migrations. Alembic resolves its connection from the same settings as the app.
- The **StackRox Central database** is accessed read-only with direct SQL. The engine requests read-only transactions through SQLAlchemy's `postgresql_readonly` execution option and uses a deliberately small connection pool. The app never writes to it.
- Source inventory and relationships (which deployments, images, and components carry which CVEs) are queried from Central directly. The app does not keep a replicated copy of the Central database.
- Narrow derived data is allowed where a feature needs it, and its refresh behavior is explicit: per-process in-memory caches refreshed periodically (effective scores, threat signals, cross-cluster namespace index; see ADR 0004, ADR 0007, ADR 0008), and application snapshots persisted in the app database by scheduled jobs (for example daily CVE history counts and the activity feed's normalized snapshots). These are owned by the app and never written back to Central.
- Feature queries and shared compatibility SQL live in `backend/app/stackrox/queries/`; dedicated cache and probe SQL lives in the owning `backend/app/stackrox/` module (see ADR 0005). App data and StackRox data are combined in Python, never across databases in SQL.

## Consequences

- App state survives StackRox upgrades and reinstalls, and StackRox data is never modified by the app.
- Most views read current Central data, but cached and snapshotted values can lag Central according to their refresh behavior, and each such reader needs its own failure policy.
- Queries depend on the Central schema of each RHACS release (handled by ADR 0005).
- The app competes with StackRox for Central database connections and must stay frugal with its pool and query cost.
- Cross-database relationships (for example a risk acceptance and the deployments it covers) cannot use foreign keys and are validated in services.
- The read-only guarantee comes from the transaction mode set by the app; the database role and credentials are an operational concern outside this decision.

## References

- [backend/app/database.py](../../backend/app/database.py)
- [backend/app/config.py](../../backend/app/config.py) (`effective_app_db_url`, `effective_stackrox_db_url`)
- [backend/alembic/env.py](../../backend/alembic/env.py)
- [backend/alembic/versions/](../../backend/alembic/versions/)
- [backend/app/stackrox/queries/](../../backend/app/stackrox/queries/)
- [backend/app/stackrox/effective_scores.py](../../backend/app/stackrox/effective_scores.py)
- [backend/app/stackrox/threat_signals.py](../../backend/app/stackrox/threat_signals.py)
- [backend/app/stackrox/namespace_access.py](../../backend/app/stackrox/namespace_access.py)
- [backend/app/models/cve_snapshot.py](../../backend/app/models/cve_snapshot.py)
- [backend/app/services/activity_service.py](../../backend/app/services/activity_service.py)
- [backend/app/tasks/scheduler.py](../../backend/app/tasks/scheduler.py) (`cve_snapshot`, `activity_collection` jobs)
- [SQLAlchemy PostgreSQL dialect: setting read-only / deferrable](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html#setting-read-only-deferrable)
