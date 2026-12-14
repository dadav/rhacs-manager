# Architecture Decision Records

This directory records the architectural decisions of RHACS Manager. Records live in [records/](records/) and follow [template.md](template.md). This overview is the mutable current index; the records themselves are an append-only archive.

ADRs are kept outside `docs/`, so the MkDocs site does not publish them and `just docs-build` does not validate them.

## When to write an ADR

Write a new ADR for important architectural decisions:

- system boundaries (components, deployment topology, integration points),
- persistence (data ownership, databases, schema strategy),
- the security or authorization model,
- the operations model (processes, scheduling, failure behavior),
- hard-to-reverse technology choices.

Routine small implementation changes need no ADR.

## Process

1. **Consult first.** Before architectural work, read the accepted records that touch the area.
2. **Number.** File name `NNNN-short-english-title.md`; `NNNN` is the highest existing number plus one. Recheck the highest number on the current target branch right before committing. Numbers are never reused.
3. **Write.** Use [template.md](template.md). The Status section of a record is always `Accepted`: it is the immutable status at recording, not the current status.
4. **Index in the same change.** Add the record to the table below in the same change that adds the record.
5. **Immutability.** From its first commit on any branch, a record is never edited, renamed, or deleted. This includes status changes and typo fixes. Corrections and changes are new ADRs. Drafts that were never committed may still be corrected.
6. **Replacement.** A new ADR that changes a decision lists every predecessor under `Supersedes` and explains the change. It fully supersedes them: when only part of a decision changes, the new ADR restates the retained part too. In this table, set the predecessor's status to `Superseded` and link the replacement in the `Superseded by` column. The predecessor file stays byte-for-byte unchanged, including its `Accepted` status.
7. **Retirement.** Discontinuing a decision without a replacement also needs a new ADR that explains the discontinuation and supersedes the retired record.
8. **Retrospective records** document decisions already in effect when written. They describe observable behavior at recording, use `unknown` for the original decision date unless it is reliably established, and never invent historic reasons or deliberations. Alternatives are described as assessed at recording.
9. **Evidence, not tunables.** Decisions state rules. Intervals, timeouts, and similar tunables stay in the code. Source paths in References are evidence at recording and may move later without invalidating the record.

## Relation to current documentation

`CLAUDE.md`, `docs/`, and the code describe current behavior and change freely. ADRs record why the architecture is shaped the way it is. When current documentation or implementation conflicts with an accepted ADR, investigate the discrepancy; an implementation is not permission to override an ADR. An architectural change needs a new ADR and consistent updates to the current documentation in the same change.

`template.md` and this overview may evolve. Records do not.

## Index

Status values: `Accepted` (in force) or `Superseded` (replaced or retired by the linked ADR).

| Number | Title | Recorded | Status | Superseded by |
| --- | --- | --- | --- | --- |
| 0001 | [Record architecture decisions as immutable ADRs](records/0001-record-architecture-decisions-as-immutable-adrs.md) | 2026-12-04 | Accepted | |
| 0002 | [Use a hub-spoke deployment model](records/0002-use-a-hub-spoke-deployment-model.md) | 2026-12-04 | Accepted | |
| 0003 | [Separate application state from StackRox data](records/0003-separate-application-state-from-stackrox-data.md) | 2026-12-04 | Accepted | |
| 0004 | [Derive authorization from namespace and cluster scope](records/0004-derive-authorization-from-namespace-and-cluster-scope.md) | 2026-12-04 | Accepted | |
| 0005 | [Centralize StackRox schema compatibility in shared queries](records/0005-centralize-stackrox-schema-compatibility-in-shared-queries.md) | 2026-12-04 | Accepted | |
| 0006 | [Centralize CVE visibility and filtering policy](records/0006-centralize-cve-visibility-and-filtering-policy.md) | 2026-12-04 | Superseded | [0011](records/0011-use-threat-signals-as-labels-only.md) |
| 0007 | [Use scope-independent effective CVE scores](records/0007-use-scope-independent-effective-cve-scores.md) | 2026-12-04 | Accepted | |
| 0008 | [Isolate threat signals from score and notification policies](records/0008-isolate-threat-signals-from-score-and-notification-policies.md) | 2026-12-04 | Superseded | [0011](records/0011-use-threat-signals-as-labels-only.md) |
| 0009 | [Run scheduled jobs in a single dedicated worker](records/0009-run-scheduled-jobs-in-a-single-dedicated-worker.md) | 2026-12-04 | Accepted | |
| 0010 | [Expose MCP through a stateless authenticated sidecar](records/0010-expose-mcp-through-a-stateless-authenticated-sidecar.md) | 2026-12-04 | Accepted | |
| 0011 | [Use threat signals as labels only](records/0011-use-threat-signals-as-labels-only.md) | 2026-12-04 | Accepted | |
| 0012 | [Expose business metrics on a network-restricted worker port](records/0012-expose-business-metrics-on-a-network-restricted-worker-port.md) | 2026-12-09 | Accepted | |
| 0013 | [Separate platform responsibility by confirmed deployment images](records/0013-separate-platform-responsibility-by-confirmed-deployment-images.md) | 2026-12-12 | Accepted | |
| 0014 | [Analyze CVE impact with OpenShift Lightspeed from the hub backend](records/0014-analyze-cve-impact-with-openshift-lightspeed-from-the-hub-backend.md) | 2026-12-13 | Superseded | [0016](records/0016-request-structured-impact-analysis-directly-from-the-model.md) |
| 0015 | [Cache organization-wide UI finding aggregates](records/0015-cache-organization-wide-ui-finding-aggregates.md) | 2026-12-13 | Accepted | |
| 0016 | [Request structured impact analysis directly from the model](records/0016-request-structured-impact-analysis-directly-from-the-model.md) | 2026-12-14 | Accepted | |
