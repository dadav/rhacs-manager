# 0013. Separate platform responsibility by confirmed deployment images

- Recorded: 2026-12-12
- Retrospective: no
- Original decision date: 2026-12-12
- Supersedes: None

## Status

Accepted

## Context

Some images in application namespaces are built and patched by a platform team, for example a Grafana image deployed next to an application. A CVE in such a namespace can affect the owning application team and the platform team at the same time. Until now remediations were unique per `(cve, namespace, cluster)`, so one team's terminal remediation hid the other team's open work, and the platform team had no separate workflow.

Constraints:

- Authorization stays derived from the current namespace and cluster pair (ADR 0004). There is no teams concept and none may be introduced.
- StackRox stays read-only; application state lives in the app database (ADR 0003).
- Visibility, thresholds, risk acceptance, suppression, alerts, digests and escalation sending must not change.

Alternatives assessed:

- Match images by name heuristics or wildcards (for example any image containing `grafana`): silently misclassifies sidecars and look-alike images and adopts new images without review.
- Introduce a platform team with its own namespace access: adds team management and changes the authorization model.
- Keep one remediation per pair and add a free-text owner: cannot express two independent workflows and their status.

## Decision

- The sec team confirms, per StackRox deployment `(cluster, namespace, deployment id)`, a non-empty set of exact image repositories (`registry/path` without tag or digest, port preserved) as platform-team owned. One rule per deployment, stored in `responsibility_rules`. Identity is immutable; an update replaces only the repository set under optimistic versioning; deleting a rule never touches workflows. A re-created rule gets a new id.
- Rules are validated against the current StackRox deployment inventory (deployments and their containers, including images without CVEs), never by deployment name alone. Only sec team may read or change rules.
- One central function maps a deployment image occurrence to a responsibility key: `rule:<rule id>` when the occurrence's deployment id and repository match a rule, otherwise `namespace`. Detail, list, exports, status aggregation and write validation all use it. There are no wildcards and no automatic adoption of new deployment ids.
- Remediations carry an immutable `responsibility_key` and are unique per `(cve, namespace, cluster, responsibility_key)`. Creating one still requires the pair to be visible; the key must match a currently affected target of the CVE in that pair. Historical rows keep their key after rule changes and remain readable and editable under the pair check.
- Aggregated remediation status compares the present remediations against the currently affected targets `(cluster, namespace, key)`; a CVE is remediated only when every current target has a terminal remediation. Without rules the pair-only computation stays in place and stale rule keys are ignored.
- A failed rule read is never treated as "no rules": it is logged, the responsibility shows as `unknown`, coverage is never reported complete because of it, and dependent writes fail with 503. Auto-resolution stays strictly pair-based and never resolves because of a rule change or a failed read.
- Remediation notifications are scoped to the remediation's pair, so a reader who lost the pair no longer sees them.
- Escalations stay pair-based; their context additionally lists platform remediations of the pair.

## Consequences

- Application and platform teams can track the same CVE in the same namespace as two workflows, and the CVE list no longer reports a CVE as remediated while one of them is still open.
- The sec team must maintain the rules when deployments are recreated with new ids; orphaned rules stay visible and are marked.
- Every consumer of remediation coverage needs the current deployment and image occurrences when rules exist, which adds one scoped StackRox read per request rather than per CVE.
- Downgrading the schema is blocked while rules, rule-keyed remediations or several remediations per pair exist; they must be removed deliberately.

## References

- [backend/app/services/responsibility_service.py](../../backend/app/services/responsibility_service.py)
- [backend/app/stackrox/queries/responsibility.py](../../backend/app/stackrox/queries/responsibility.py)
- [backend/app/models/responsibility_rule.py](../../backend/app/models/responsibility_rule.py)
- [backend/alembic/versions/035_responsibility_rules.py](../../backend/alembic/versions/035_responsibility_rules.py)
- [backend/app/services/cve_filter_service.py](../../backend/app/services/cve_filter_service.py) (`compute_remediation_status`)
- [ADR 0003](0003-separate-application-state-from-stackrox-data.md), [ADR 0004](0004-derive-authorization-from-namespace-and-cluster-scope.md)
