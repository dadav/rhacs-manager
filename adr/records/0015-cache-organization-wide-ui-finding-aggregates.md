# 0015. Cache organization-wide UI finding aggregates

- Recorded: 2026-12-13
- Retrospective: no
- Original decision date: 2026-12-13
- Supersedes: None

## Status

Accepted

## Context

The dashboard and CVE views repeatedly aggregate the same deployed RHACS findings. Sharing aggregate data within each API process reduces Central reads without adding a database or shared cache service. Caching API responses would tie freshness to mutable application state and require keys for authorization scopes and user filters.

## Decision

The API process refreshes immutable organization-wide RHACS aggregates asynchronously. Each load publishes atomically, concurrent refresh calls coalesce, and a missing, failed, or expired load can be served by the live query. Data is eligible for reuse for less than five minutes measured from the start of its fetch.

The dashboard, CVE list, and grouped CVE UI routes may use these aggregates after resolving an authorized unrestricted scope. The grouped views reuse data for their default unfiltered scope. Browser fetch metadata selects the UI read path and confers no permissions. Scoped and empty views use the authorized live path. Background jobs, exports, and non-UI callers continue using live data.

The aggregates contain RHACS facts independent of settings and users. Requests still apply current thresholds, priorities, acceptances, suppressions, remediation state, and other user filters. Effective scores are resolved at request time over the raw aggregates. Threat signals keep their independent refresh and failure policy. Dashboard location membership and recent occurrences are stored separately so namespace, cluster, and rolling trend rules can be reapplied per request.

## Consequences

Each API replica spends memory and periodic Central read capacity on its own aggregate data. Cold starts and failed refreshes can increase request latency. Replicas may see different scan membership within the freshness window. The live path remains necessary for authorization scopes and for refresh failures.

## References

- [ADR 0005](0005-centralize-stackrox-schema-compatibility-in-shared-queries.md)
- [ADR 0006](0006-centralize-cve-visibility-and-filtering-policy.md)
- [ADR 0007](0007-use-scope-independent-effective-cve-scores.md)
- [ADR 0011](0011-use-threat-signals-as-labels-only.md)
