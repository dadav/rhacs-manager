# 0005. Centralize StackRox schema compatibility in shared queries

- Recorded: 2026-12-04
- Retrospective: yes
- Original decision date: unknown
- Supersedes: None

## Status

Accepted

## Context

ADR 0003 reads the StackRox Central database with direct SQL. That schema belongs to StackRox and changes between releases. At recording, the supported minimum is RHACS 5.0.0, and Central holds image-keyed CVE rows in one of two shapes:

- the **v2 model** (`image_cves_v2.imageidv2` to `images_v2.id`, reached from `deployments_containers.image_idv2`), which receives all new scan data, and
- the **legacy model** (`image_cves_v2.imageid` as the image digest, reached from `deployments_containers.image_id`), frozen since the ACS 4.11 upgrade and pruned by later releases.

Several older table paths (`image_cve_edges`, `image_cves`, `image_component_cve_edges`, `image_components`) are unusable for this app; joins through `image_components` silently return no rows. Errors of this kind do not fail loudly; they return wrong or empty data.

Alternatives as assessed at recording:

- Letting each query handle schema differences: repeats subtle join rules and lets them drift.
- Using only the v2 model: would drop images that still have only legacy scan data.

## Decision

- Feature queries and the shared deployment and CVE compatibility SQL live in the `backend/app/stackrox/queries/` package.
- A few readers own dedicated SQL in their `backend/app/stackrox/` module because the query is the module's whole purpose: the effective-score and threat-signal cache refreshes and the schema probe. They follow the same table rules.
- CVE data comes from `image_cves_v2` and component data from `image_component_v2`, joined by `image_component_v2.id = image_cves_v2.componentid`. The legacy edge tables and `image_components` are not used.
- Queries that need deployment-scoped CVE rows build on the shared `CVE_ROWS_CTE` in `_common.py`. It prefers v2 rows per image and falls back to legacy rows only for images without v2 scan data. Queries do not join `image_cves_v2` to deployments themselves.
- The app declares the StackRox columns it depends on in one list (`REQUIRED_STACKROX_COLUMNS` in `schema_check.py`). A time-bounded probe runs during startup, and its failure or a missing column is logged without preventing startup. The same probe runs on every readiness check, where a missing column makes `/ready` report not ready.
- Supporting a newer StackRox schema starts in the shared query layer and the required-column list, and includes an audit of the dedicated readers above and of feature queries that touch changed tables.

## Consequences

- Most schema knowledge, in particular the dual image model, has one home, which keeps StackRox upgrades contained.
- Dedicated readers are outside the shared package, so they are easy to miss in an upgrade audit.
- A Central database that lacks a required column is visible as a failed readiness check. The probe only checks column presence; changed semantics, renamed meanings, or wrong SQL are not detected by it and need tests and review.
- The legacy fallback branch costs query complexity even when the legacy side is nearly empty.
- Developers must know the shared CTE and must not reintroduce direct legacy joins; this is enforced by review and tests, not by the database.

## References

- [backend/app/stackrox/queries/_common.py](../../backend/app/stackrox/queries/_common.py) (`CVE_ROWS_CTE`)
- [backend/app/stackrox/queries/](../../backend/app/stackrox/queries/)
- [backend/app/stackrox/effective_scores.py](../../backend/app/stackrox/effective_scores.py) (`FEED_SCORES_SQL`)
- [backend/app/stackrox/threat_signals.py](../../backend/app/stackrox/threat_signals.py) (`THREAT_SIGNALS_SQL`)
- [backend/app/stackrox/schema_check.py](../../backend/app/stackrox/schema_check.py)
- [backend/app/main.py](../../backend/app/main.py) (`/ready`, startup schema probe)
- [backend/tests/test_schema_check.py](../../backend/tests/test_schema_check.py)
- [CLAUDE.md](../../CLAUDE.md) (StackRox query rules, ACS 4.11 dual image model)
