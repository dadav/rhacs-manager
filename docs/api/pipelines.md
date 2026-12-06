# CI/CD with ACS

RHACS Manager is not a CI/CD security gate. Use the ACS-native `roxctl` CLI in pipelines. This page explains the split and shows CI-neutral `bash` examples you can run in any CI system that provides a shell.

## Responsibilities

| Tool | Role |
|------|------|
| ACS (Central, Scanner, `roxctl`) | Scans images and evaluates security policies at build and deploy time. Its policy decisions are the gate. |
| RHACS Manager | Reads the CVE data ACS already holds for **deployed** workloads and helps teams prioritize and manage it: priorities, remediation tracking, risk acceptances, suppressions, notifications. |

RHACS Manager does not scan images and does not configure ACS. Its CVSS/EPSS filtering, suppression rules, remediation states, and risk acceptances are stored in its own database and do not change how ACS evaluates policies. A risk acceptance in RHACS Manager does not let an image pass `roxctl image check`. To change what fails a pipeline, change the policy in ACS (**Platform Configuration** > **Policy Management**).

Do not use the RHACS Manager API, exports, or badges as a pipeline gate.

## Prerequisites

| Item | Requirement |
|------|-------------|
| `roxctl` | Pin the release to your Central version. Red Hat publishes version-specific binaries and a `rhacs-roxctl-rhel9` container image; see [Installing the roxctl CLI][install]. |
| `ROX_ENDPOINT` | Central `host:port`, for example `central.example.com:443`. This is the ACS Central address, not the RHACS Manager URL. |
| `ROX_API_TOKEN` | ACS API token, injected from a masked CI secret. Create it with the **Continuous Integration** system role, which Red Hat documents as having the required permissions (read and write on the `Image` resource). Do not use an `Admin` token. Red Hat also recommends short-lived tokens for CI/CD where your identity provider supports it; see [Authenticating by using the roxctl CLI][auth]. |
| `ROX_CA_CERT_FILE` | Only if Central's certificate is signed by a private CA: path to that CA bundle, provided by your platform team. |
| Registry access | Central must be able to pull the image metadata from your registry. Configure an image registry integration in ACS; see [Integrating with CI systems][ci]. Your CI system's push credentials are not used by `roxctl`. |
| `IMAGE_REF` | The image you just pushed, as an immutable digest reference: `registry.example.com/team/app@sha256:<digest>`. Take it from your build tool's push output, never from a tag. |

`roxctl` reads `ROX_ENDPOINT`, `ROX_API_TOKEN`, and `ROX_CA_CERT_FILE` from the environment, so the examples pass no secrets on the command line. Keep the token out of command-line arguments, logs, and committed files, and do not run the scripts with `set -x`.

Never disable TLS verification (`--insecure-skip-tls-verify`, `--insecure`, `--plaintext`, or their `ROX_*` environment variables). Fix the trust chain with `ROX_CA_CERT_FILE` instead.

## Failure Behavior

Each example uses `set -euo pipefail` and lets `roxctl`'s exit code decide the job result. Do not wrap `roxctl` in `|| true`, and do not parse its JSON to build your own pass/fail rule.

- `roxctl image check` exits non-zero when a violated policy has **build-time enforcement** enabled.
- `roxctl deployment check` exits non-zero when a violated policy has **deploy-time enforcement** enabled.
- Violations of policies without enforcement are printed but do not fail the job. Which violations fail a pipeline is therefore defined by each policy's lifecycle stages and enforcement settings in ACS.
- Technical failures (unreachable Central, TLS or token errors, missing permissions, image not pullable by Central) also exit non-zero, after the built-in retries, and stop the job.

## Image Scan Report

Writes the components and vulnerabilities ACS finds in the image to a JSON file you can publish as a build artifact. A scan report is not a gate: it lists findings but does not apply your ACS policies.

```bash
#!/usr/bin/env bash
set -euo pipefail
: "${ROX_ENDPOINT:?set ROX_ENDPOINT to the Central host:port}"
: "${ROX_API_TOKEN:?provide ROX_API_TOKEN from a CI secret}"
: "${IMAGE_REF:?set IMAGE_REF to the pushed image digest reference}"
[[ "$IMAGE_REF" == *@sha256:* ]] || { echo "IMAGE_REF must be name@sha256:<digest>" >&2; exit 1; }

roxctl image scan --image "$IMAGE_REF" --output json > image-scan.json
```

## Image Policy Gate

Evaluates the pushed image against your ACS build-time policies.

```bash
#!/usr/bin/env bash
set -euo pipefail
: "${ROX_ENDPOINT:?set ROX_ENDPOINT to the Central host:port}"
: "${ROX_API_TOKEN:?provide ROX_API_TOKEN from a CI secret}"
: "${IMAGE_REF:?set IMAGE_REF to the pushed image digest reference}"
[[ "$IMAGE_REF" == *@sha256:* ]] || { echo "IMAGE_REF must be name@sha256:<digest>" >&2; exit 1; }

roxctl image check --image "$IMAGE_REF"
```

Add `--output junit` or `--output sarif` if your CI system displays those report formats.

## Deployment Policy Gate

Evaluates the rendered Kubernetes manifest against your ACS deploy-time policies, including policies on the images it references. Render the manifest with your usual tooling first and make it reference the same `IMAGE_REF` digest that you checked above.

```bash
#!/usr/bin/env bash
set -euo pipefail
: "${ROX_ENDPOINT:?set ROX_ENDPOINT to the Central host:port}"
: "${ROX_API_TOKEN:?provide ROX_API_TOKEN from a CI secret}"
: "${IMAGE_REF:?set IMAGE_REF to the pushed image digest reference}"
: "${MANIFEST:?set MANIFEST to the rendered deployment YAML file}"
grep -qF -- "$IMAGE_REF" "$MANIFEST" || { echo "$MANIFEST does not reference $IMAGE_REF" >&2; exit 1; }

roxctl deployment check --file "$MANIFEST"
```

Add `--cluster <name>` and `--namespace <namespace>` to evaluate with the target cluster's context (network policies, RBAC, services). `--namespace` applies only to objects without a namespace in their specification; it defaults to `default`.

## Official Documentation

The links point to the Red Hat documentation for ACS 5.0, the minimum release RHACS Manager supports. If your Central runs a newer release, use the version selector on those pages, because flags and defaults can change. The examples above follow the 5.0 command reference; they were not run against a live Central as part of this documentation.

- [Installing the roxctl CLI][install]
- [Authenticating by using the roxctl CLI][auth]
- [Checking policy compliance][compliance]
- [Integrating with CI systems][ci]
- [roxctl CLI command reference][reference]

[install]: https://docs.redhat.com/en/documentation/red_hat_advanced_cluster_security_for_kubernetes/5.0/html/roxctl_cli/installing-the-roxctl-cli-1
[auth]: https://docs.redhat.com/en/documentation/red_hat_advanced_cluster_security_for_kubernetes/5.0/html/roxctl_cli/using-the-roxctl-cli-1
[compliance]: https://docs.redhat.com/en/documentation/red_hat_advanced_cluster_security_for_kubernetes/5.0/html/roxctl_cli/checking-policy-compliance-1
[ci]: https://docs.redhat.com/en/documentation/red_hat_advanced_cluster_security_for_kubernetes/5.0/html/integrating/integrate-with-ci-systems
[reference]: https://docs.redhat.com/en/documentation/red_hat_advanced_cluster_security_for_kubernetes/5.0/html/roxctl_cli/roxctl-cli-command-reference
