# 0008. Isolate threat signals from score and notification policies

- Recorded: 2026-12-04
- Retrospective: yes
- Original decision date: unknown
- Supersedes: None

## Status

Accepted

## Context

RHACS 5.0 added two nullable per-row flags to `image_cves_v2`: CISA Known Exploited Vulnerability (KEV) and known ransomware campaign. Like scores (ADR 0007), they are stored per image row and only rescanned images pick up updates. Both scores and these flags affect filtering: scores through the CVSS/EPSS thresholds, the KEV flag through an opt-in threshold bypass and the KEV and ransomware filters (ADR 0006). For the flags, stale data or data presented as known when it is not would silently show or hide exploited CVEs, so they get a stricter freshness contract than scores. At recording, notifications and other automation follow a threshold policy that does not use these flags, and that policy is kept isolated from them.

Alternatives as assessed at recording:

- Embedding the flags in the shared CVE row CTE or in the score map: couples their freshness and failure handling to scores and silently changes every consumer, including automation.
- Falling back to raw rows or treating missing data as "not KEV": would present unknown as safe.

## Decision

- Threat signals are read only through a dedicated per-process cache (`backend/app/stackrox/threat_signals.py`) with its own refresh task and lock. It never touches the effective-score state or its failure handling.
- Per CVE and per flag, the newest non-NULL v2 row by scan time wins (ties combine with OR). A CVE with only legacy or NULL data is **unknown**, never treated as `False`.
- The cache never decides membership or visibility. Callers scope first and only enrich results or bypass thresholds for CVEs they may already see.
- There is no fallback. With no snapshot loaded, or a snapshot older than a freshness limit, reading the cache raises `ThreatSignalsUnavailable`. Interactive views that opted in turn this into a `503 threat_signals_unavailable` error. The freshness limit and retry delays are tunables in the code.
- Use of threat signals is an explicit opt-in. At recording, request-time views opt in (for example the CVE list and detail, exports, image views, and the dashboard), as does the daily CVE snapshot job, which skips its run when signals are unavailable. Notifications, digests, alerts, subscriptions, escalations, and badges never read the cache. A KEV threshold bypass is built only through the shared bypass function (ADR 0006).
- One snapshot is captured per request or job and passed on, so a single response never mixes snapshots.
- Nothing is automatically prioritized from threat signals.

## Consequences

- Notifications and automation paths that do not opt in keep their existing behavior whether or not threat signals are available. The daily CVE snapshot is the explicit exception.
- A Central outage or stalled refresh makes opted-in views fail visibly instead of hiding or showing KEV CVEs wrongly.
- Unknown flags are surfaced as unknown, so filters for KEV or ransomware match only confirmed `True` values.
- The policy is easy to violate by importing the cache in background code; a policy test guards the boundary.
- Each process runs a second refresh query against Central.

## References

- [backend/app/stackrox/threat_signals.py](../../backend/app/stackrox/threat_signals.py)
- [backend/app/services/cve_filter_service.py](../../backend/app/services/cve_filter_service.py) (`require_threat_signals`, `threshold_bypass_ids`, `fetch_filtered_cves`)
- [backend/app/main.py](../../backend/app/main.py) (lifespan refresh task)
- [backend/tests/test_threat_signal_policy.py](../../backend/tests/test_threat_signal_policy.py)
- [backend/tests/test_threat_signals.py](../../backend/tests/test_threat_signals.py)
- [backend/tests/test_threat_signals_pg.py](../../backend/tests/test_threat_signals_pg.py)
