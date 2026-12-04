# 0011. Use threat signals as labels only

- Recorded: 2026-12-04
- Retrospective: no
- Original decision date: 2026-12-04
- Supersedes: [0006. Centralize CVE visibility and filtering policy](0006-centralize-cve-visibility-and-filtering-policy.md), [0008. Isolate threat signals from score and notification policies](0008-isolate-threat-signals-from-score-and-notification-policies.md)

## Status

Accepted

## Context

ADR 0006 and ADR 0008 let CISA KEV CVEs bypass the CVSS/EPSS noise floor in views that opted in to threat signals, and made the daily CVE snapshot job opt in too. In practice this made the shown CVE set depend on a second, external policy: teams saw low-score CVEs appear in their lists and dashboard counts, interactive views and automation (notifications, digests, escalations, badges) counted different sets, and the history chart jumped on the day the bypass started. The product decision is that the CVSS/EPSS thresholds alone decide noise filtering and KEV is a visual indicator.

Alternatives assessed:

- Keep the bypass but make it configurable: adds a setting for a fixed product rule and keeps two divergent policies.
- Auto-prioritize KEV CVEs instead: changes workflow state from an external feed; rejected in ADR 0008 and still rejected.

## Decision

Retained from ADR 0006:

- Interactive CVE result membership is computed by one shared service, `fetch_filtered_cves`. List, export, component roll-up, and image views take their CVE set from it; views that cannot use it directly (the dashboard) apply the same visibility logic so their counts match.
- Permissions come first: scoped SQL decides which CVEs a user may see. Nothing in the filtering policy widens namespace visibility.
- Thresholds are conjunctive (CVSS and EPSS) and are resolved for request-time views by `resolve_view_thresholds`. The sec team gets no floor there. Any user can opt out per request (`ignore_thresholds`); this never widens visibility.
- Background code that reuses `fetch_filtered_cves` inherits its threshold resolution for the recipient. Other background jobs and badges apply the global thresholds directly and never use the per-request opt-out.
- Suppression rules and remediated-CVE display are applied inside the shared membership path.

Retained from ADR 0008:

- Threat signals are read only through the dedicated per-process cache (`backend/app/stackrox/threat_signals.py`) with its own refresh task and lock, independent of effective scores.
- Per CVE and per flag, the newest non-NULL v2 row by scan time wins (ties combine with OR). Legacy-only or NULL data is unknown, never `False`.
- No fallback: without a fresh snapshot, reading the cache raises `ThreatSignalsUnavailable`, which opted-in interactive views turn into `503 threat_signals_unavailable`.
- Use is an explicit opt-in (`include_kev`); one snapshot is captured per request and passed on. Nothing is auto-prioritized from threat signals.

Changed:

- Exceptions to the threshold floor are built in one place (`threshold_bypass_ids`) and are only manually prioritized CVEs and CVEs with active risk acceptances. Threat signals never bypass the floor or explicit `cvss_min` / `epss_min` filters.
- Threat signals only label CVEs (`is_kev`, `known_ransomware_campaign`), feed the explicit `kev_only` / `ransomware_only` filters and the dashboard KEV/ransomware stat cards, and rank inside the already filtered "fix first" list.
- No scheduled job reads the cache, including the daily CVE snapshot. Notifications, digests, alerts, subscriptions, escalations, and badges never read it.

## Consequences

- Interactive views, automation, and the history chart use one threshold policy, so their counts agree again.
- A KEV CVE below the thresholds is hidden like any other low-score CVE; users who want to see it use `ignore_thresholds` or prioritize it manually.
- The daily snapshot no longer depends on Central's threat-signal freshness and never skips for that reason.
- A policy test still guards that background code does not import the cache.

## References

- [backend/app/services/cve_filter_service.py](../../backend/app/services/cve_filter_service.py) (`threshold_bypass_ids`, `fetch_filtered_cves`, `resolve_view_thresholds`)
- [backend/app/stackrox/threat_signals.py](../../backend/app/stackrox/threat_signals.py)
- [backend/app/routers/dashboard.py](../../backend/app/routers/dashboard.py)
- [backend/app/tasks/scheduler.py](../../backend/app/tasks/scheduler.py) (`run_cve_snapshot`)
- [backend/tests/test_threat_signal_policy.py](../../backend/tests/test_threat_signal_policy.py)
