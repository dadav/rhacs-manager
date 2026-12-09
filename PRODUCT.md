# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Primary: application and development teams that own OpenShift namespaces (`team_member` role). They open the app to see which CVEs affect their deployments, decide what to fix first, and move each item to a resolution: remediation, risk acceptance, or suppression of a false positive. The UI optimizes for this job first.

Secondary: the security team (`sec_team`), acting as auditors. They watch org-wide posture, review multi-namespace risk acceptances, follow escalations, and consume the audit log and digests. Their views must stay fully functional but do not set the default priorities.

Also present: wildcard all-namespace users. They see every namespace but remain team members, not security team.

## Product Purpose

Self-service CVE management on top of Red Hat Advanced Cluster Security (RHACS). Teams see only the vulnerabilities in namespaces they are allowed to access and can act on them without going through the security team. Success means teams fix the likely-exploited CVEs first and every open CVE has a visible owner and path to resolution.

## Positioning

Namespace-scoped, self-service workflow over RHACS data, with EPSS-driven prioritization as a core product rule. Access comes from Kubernetes RBAC and namespace annotations rather than a separate team model, so teams get a view of exactly their own risk, plus the workflows (risk acceptance, remediation, escalation, comments, subscriptions) that the RHACS console itself does not provide.

Audience: built internal-first for one organization's OpenShift fleet; adoption by other RHACS users is a secondary, later goal (Apache 2.0, public releases and docs).

## Operating Context

- Deployed on OpenShift via Helm in hub/spoke mode; users reach it through OpenShift OAuth on their cluster.
- Users already work in the OpenShift web console and the RHACS console; this app sits beside them in the same daily workflow.
- Data comes read-only from the StackRox Central DB; app state (workflows, comments, settings) lives in its own DB.
- Email (digests, alerts, mentions, review requests) and in-app notifications pull users back into the app.
- An MCP server sidecar lets AI assistants query the same scoped data.

## Capabilities and Constraints

- Views: dashboard, CVE list (by CVE, image, component), CVE and image detail, priorities, risk acceptances, remediations, escalations, suppression rules, badges, audit log, settings, FAQ, release notes.
- Visibility rules (namespace scoping, CVSS/EPSS thresholds, prioritized and risk-accepted CVEs bypassing thresholds) are product rules, documented in `CLAUDE.md` and `docs/`; UI work must never imply wider visibility than the backend grants.
- Language: German-first with formal "Sie"; English is a full secondary translation.
- Terminology follows RHACS/StackRox and the existing German UI (Schwachstellen, Risikoakzeptanzen, CVE-Prioritäten, Eskalationen).

## Brand Commitments

- Must feel native to OpenShift and RHACS: built on PatternFly 6 and consistent with the OpenShift and RHACS consoles users already know.
- Light and dark mode are both first-class and must stay readable.
- Product name: RHACS Manager (docs also use "RHACS CVE Manager").

## Evidence on Hand

- Product screenshot: `ui.png` (dashboard).
- User, deployment, API, and architecture docs: `docs/`.
- Architecture decisions: `adr/`.
- Favicon: `frontend/public/favicon.svg`.
- No testimonials, adoption figures, or external customers exist; do not fabricate them.

## Product Principles

1. Team first: the fastest path is from "what affects my namespaces" to "what do I fix next and how".
2. Exploitability over raw severity: EPSS-driven prioritization shapes ordering and emphasis everywhere.
3. Never overstate scope: what a user sees reflects exactly their access, and the UI explains why something is hidden or filtered.
4. Native, not novel: behave and look like part of the OpenShift/RHACS toolset so users need no relearning.
5. Every CVE has a path to resolution: remediation, risk acceptance, or suppression is always reachable from where the CVE is shown.

## Accessibility & Inclusion

WCAG 2.2 AA is the required standard, in both light and dark mode and in both languages.
