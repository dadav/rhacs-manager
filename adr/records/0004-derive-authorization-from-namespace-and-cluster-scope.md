# 0004. Derive authorization from namespace and cluster scope

- Recorded: 2026-12-04
- Retrospective: yes
- Original decision date: unknown
- Supersedes: None

## Status

Accepted

## Context

Users must only see CVEs in namespaces they may access, while a security team needs organization-wide visibility and some exclusive actions. Namespace ownership already exists on the clusters (namespace annotations, OpenShift groups). The same namespace name can exist on several clusters with different owners.

Alternatives as assessed at recording:

- An app-managed team model with persisted membership: duplicates cluster ownership data and goes stale when annotations or groups change.
- Matching namespaces by name only: wrong as soon as one name exists on several clusters.

## Decision

Authentication is resolved per request in a fixed order (`_authenticate` in `backend/app/auth/middleware.py`):

1. **Dev mode** (`DEV_MODE=true`): identity and scope come from `DEV_USER_*` settings. Local development only.
2. **Spoke proxy**: a request carrying an `X-Api-Key` that matches one of the configured spoke API keys (constant-time comparison) is trusted to carry identity in `X-Forwarded-*` headers set by the frontend pod's proxy chain (oauth-proxy and auth-header-injector, see ADR 0002).
3. **OIDC JWT** fallback for direct hub access: an RS256 bearer token validated against the configured issuer's JWKS, audience, and issuer; namespaces may come from a token claim.

Authorization rules:

- Visibility is a request-scoped list of exact `(namespace, cluster)` pairs, or a wildcard `*` for all namespaces. It is never persisted as access control and never matched by namespace name alone.
- There is no team concept in the app and no app-side membership administration.
- The `sec_team` role comes only from membership in the configured sec-team group. Wildcard namespace visibility does not grant the sec-team role or its actions.
- The auth-header-injector resolves namespace access from cluster annotations through a cache that fails closed: when the cache has not been refreshed successfully within its maximum age, it forwards no annotation-based namespaces.
- Only in spoke-proxy auth, the backend may add namespaces annotated for the user or the user's groups on **peer** clusters of the origin cluster. Peers exist only through explicit cluster sets (`CROSS_CLUSTER_ACCESS_SETS`, empty by default). The origin cluster's namespaces always come from the forwarded headers. Peer data comes from a per-process index of StackRox namespace annotations that also fails closed: when it is stale or failed to load, requests get origin-only visibility, not an error.
- Endpoints may narrow a user's pairs (for example to a sidebar scope) but must never widen them.
- User-targeted notification jobs (for example the team digest and team CVE alerts) use per-user namespace snapshots recorded at sign-in to choose recipients and scope. These snapshots never authorize access.

## Consequences

- Request authorization reflects upstream ownership data (annotations, groups) once the involved caches have refreshed, within their freshness limits and fail-closed behavior. No membership is administered in the app.
- Cluster-side changes therefore take effect with some delay, and a prolonged refresh failure removes annotation-based access instead of keeping stale grants.
- The hub fully trusts forwarded headers from any holder of a spoke API key, so the keys and the frontend pod's network boundary are security-critical.
- Every feature that reads or writes scoped data must take the user's pairs and respect exact cluster matching.
- Cross-cluster trust is an explicit operator choice; clusters should only share a set when they share identity and admin trust.

## References

- [backend/app/auth/middleware.py](../../backend/app/auth/middleware.py) (`_authenticate`, `_handle_spoke_proxy`, `_handle_oidc_jwt`, `CurrentUser`)
- [backend/app/config.py](../../backend/app/config.py) (`spoke_api_keys`, `sec_team_group`, `cross_cluster_access_sets`)
- [backend/app/stackrox/namespace_access.py](../../backend/app/stackrox/namespace_access.py)
- [backend/app/services/namespace_snapshot.py](../../backend/app/services/namespace_snapshot.py)
- [backend/app/services/team_notifications.py](../../backend/app/services/team_notifications.py)
- [auth-header-injector/main.go](../../auth-header-injector/main.go) (`nsCache`, token info cache)
- [backend/tests/test_cross_cluster_access.py](../../backend/tests/test_cross_cluster_access.py)
- [backend/tests/test_oidc_jwt.py](../../backend/tests/test_oidc_jwt.py)
- [backend/tests/test_auth_parsing.py](../../backend/tests/test_auth_parsing.py)
