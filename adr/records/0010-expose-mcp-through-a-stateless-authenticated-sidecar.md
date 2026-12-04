# 0010. Expose MCP through a stateless authenticated sidecar

- Recorded: 2026-12-04
- Retrospective: yes
- Original decision date: unknown
- Supersedes: None

## Status

Accepted

## Context

Users want AI assistants to query and act on their CVE data through the Model Context Protocol (MCP). The assistant must see exactly what the signed-in user sees (ADR 0004) and must not get a separate authorization path. The frontend pod already authenticates users and resolves their identity and namespace scope (ADR 0002), and it runs as several replicas behind a Kubernetes Service without session affinity.

Alternatives as assessed at recording:

- MCP endpoints inside the backend: the hub backend does not run the cluster-local auth chain, so it would need its own MCP authentication and scope resolution.
- A separately deployed MCP service with its own credentials: a second authorization model to keep consistent.
- Stateful MCP sessions: break when consecutive requests reach different replicas.

## Decision

- MCP is served by an optional `mcp-server` sidecar in the frontend pod, on both hub and spokes.
- Clients reach it only through the existing auth chain: oauth-proxy authenticates, auth-header-injector sets the identity and scope headers, and nginx routes `/mcp` to the sidecar over pod loopback. The sidecar trusts the forwarded `X-Forwarded-*` headers and rejects requests without a forwarded user.
- An optional plain-HTTP listener for MCP clients is a second oauth-proxy listener, not a direct sidecar port, so it is authenticated by oauth-proxy as well. The frontend NetworkPolicy admits only oauth-proxy ports; the sidecar port is never exposed directly.
- The sidecar holds no data and no database access. It calls the backend REST API, forwarding the user's identity headers (including the origin cluster) with an API key the backend accepts for spoke-proxy auth: on the hub the `MCP_API_KEY` secret entry, on spokes the spoke's `SPOKE_API_KEY`. Each value must match one of the backend's `SPOKE_API_KEYS`. The backend applies the same authorization as for browser requests.
- The MCP HTTP transport is stateless, so any replica can serve any request.
- `MCP_READONLY` disables registration of all write tools.

## Consequences

- Every available MCP tool is subject to the same backend authorization as the user's browser calls, so no new authorization rules exist. The configured read-only mode can restrict it further, and the tool set may expose only a subset of UI features.
- MCP depends on the frontend pod and the backend API; it has no offline or direct-database mode.
- Every MCP capability needs a backend endpoint first, and the sidecar must forward the full identity header set or users lose scope.
- Stateless transport rules out server-held session state for MCP features.
- Adding any new port to the frontend pod must keep it behind oauth-proxy or give it its own authentication.
- The forwarded-header identity path is only proven end to end by an HTTP integration test, because the dev backend ignores those headers.

## References

- [mcp-server/mcp_server/server.py](../../mcp-server/mcp_server/server.py) (`HTTP_TRANSPORT_OPTIONS`, `_extract_auth`, write-tool registration)
- [mcp-server/mcp_server/api_client.py](../../mcp-server/mcp_server/api_client.py)
- [mcp-server/mcp_server/config.py](../../mcp-server/mcp_server/config.py)
- [frontend/nginx.conf](../../frontend/nginx.conf) and [frontend/nginx.conf.spoke](../../frontend/nginx.conf.spoke) (`/mcp`)
- [deploy/helm/rhacs-manager/templates/frontend-deployment.yaml](../../deploy/helm/rhacs-manager/templates/frontend-deployment.yaml)
- [deploy/helm/rhacs-manager/templates/_helpers.tpl](../../deploy/helm/rhacs-manager/templates/_helpers.tpl)
- [deploy/helm/rhacs-manager/templates/frontend-networkpolicy.yaml](../../deploy/helm/rhacs-manager/templates/frontend-networkpolicy.yaml)
- [deploy/helm/rhacs-manager/templates/mcp-secret.yaml](../../deploy/helm/rhacs-manager/templates/mcp-secret.yaml)
- [mcp-server/tests/test_mcp_http_integration.py](../../mcp-server/tests/test_mcp_http_integration.py)
- [docs/mcp-server.md](../../docs/mcp-server.md)
