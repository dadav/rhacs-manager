# 0016. Request structured impact analysis directly from the model

- Recorded: 2026-12-14
- Retrospective: no
- Original decision date: 2026-12-14
- Supersedes: [0014](0014-analyze-cve-impact-with-openshift-lightspeed-from-the-hub-backend.md)

## Status

Accepted

## Context

The previous integration often returned invalid JSON. It is unclear where the response changed. Repairing incomplete text risks presenting a partial analysis as complete. The model gateway can instead receive a schema and return an explicit completion status.

## Decision

- Only the hub backend makes one direct HTTPS Chat Completions request per confirmed analysis. This optional feature is off by default. A mounted API key authenticates the backend, not a user or Kubernetes identity. Spokes proxy requests and the worker has no model access.
- Preview and analysis independently enforce scope and require current findings for exactly one affected deployment. Send only the previewed categories of CVE and package data with neutral image labels, not workload identifiers. Reject oversized input rather than truncating it.
- Separate localized instructions from untrusted JSON findings. Supply no tools or conversation history. Require a completed answer and validate its JSON against the same schema used for constrained generation. Do not repair, retry or fall back to free text.
- Render the result as advisory text only. Never persist it or change remediation or risk decisions. Log only operational metadata, not prompts, credentials or answers.

## Consequences

Operators must approve the provider's data handling, provision credentials in the hub namespace and choose a gateway that supports structured responses. Schema conformance does not guarantee factual accuracy. The inbound MCP service remains independent.

## References

- [Configuration](../../docs/configuration.md#direct-llm-impact-analysis)
- [vLLM structured outputs](https://docs.vllm.ai/en/stable/features/structured_outputs/)
