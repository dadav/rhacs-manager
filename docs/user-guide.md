# User Guide

This guide follows the day-to-day workflows in the RHACS CVE Manager UI. Page names and actions are shown using the English UI labels.

See [Configuration](configuration.md) for threshold and notification settings, and [Security Model](security.md) for the namespace and RBAC rules behind what each user can see.

If the **Session expired** dialog appears after inactivity, choose **Log in again** to return to the same page after authentication. The app waits for you to choose the button; signing in reloads the page and discards unsaved input.

## Roles at a Glance

| User type | What they can do |
|----------|-------------------|
| `team_member` | Work on CVEs in accessible namespaces, self-manage remediations end to end (including resolving them), request risk acceptances (single-namespace scopes are approved immediately) and suppression rules, create badges |
| `sec_team` | Acts as an auditor: reviews audit data and the weekly digest, approves or rejects multi-team risk acceptances (`all` or multiple namespaces) and suppression rules, changes priorities, and edits settings. Sec team does not gate single-team daily work. |
| Wildcard all-namespace user | Still a `team_member`, but receives `X-Forwarded-Namespaces: *` from the spoke and can browse all namespaces without gaining `sec_team` actions |

!!! note
    Wildcard all-namespace access changes visibility scope, not role. These users still follow the non-security-team CVSS/EPSS thresholds by default and cannot approve multi-team risk acceptances.

## Selecting a scope

The cluster and namespace menus at the top of the sidebar narrow most views to one cluster, one namespace, or both. They only offer clusters and namespaces you can access; when a cluster is selected, the namespace menu lists only that cluster's namespaces.

- Opening a menu puts the cursor in its search field. Typing filters the list immediately by any part of the name, ignoring upper and lower case. The **x** button clears the search.
- **All clusters** and **All namespaces** stay at the top of the menu, even when the search finds nothing and the menu shows **No results**.
- Only choosing an entry changes the scope. Typed text is never applied as a cluster or namespace, and closing the menu discards the search but keeps the current selection.
- Keyboard: arrow keys move from the search field into the list and between entries, Enter selects the focused entry, Escape closes the menu, and Tab leaves it without selecting anything.
- Switching the cluster keeps the selected namespace when it also exists on the new cluster; otherwise the namespace resets to **All namespaces**.

The selection is stored in the page URL (`cluster` and `ns`), so it survives navigation and can be shared as a link.

## Dashboard

The **Dashboard** page is the operational starting point. Every card or chart is filtered to the namespaces the current user can access, except that `sec_team` sees the full fleet.

The CVE stat cards (**Total CVEs**, **Fixable critical CVEs**, **Fix available > N days**, **CISA KEV**, **Known ransomware campaign**, **In remediation**), the CVE highlight sections, and the current CVE charts describe the **current** CVE set: the same CVEs as the default **Vulnerabilities** list in the same scope. CVEs hidden by a false-positive suppression and fully remediated CVEs are left out. A CVE counts as fully remediated when every namespace and cluster in the selected scope where RHACS still reports it has a `resolved`, `wont_fix`, or legacy `verified` remediation. A CVE with a completed remediation in only some of those namespaces stays current. Because the check uses the selected scope, a CVE fixed in one namespace can disappear when you select that namespace and still count when you select a wider scope. **Escalations**, **Open risk acceptances**, **Mean Time to Remediate by Severity**, and the **Risk Acceptance Pipeline** are independent workflow metrics with their own rules. **CVE totals over time** is the exception among the charts: it shows stored daily history (see below).

When no CVEs are visible in the selected scope (for example because all of them were fixed, fall below the thresholds, or are suppressed), the dashboard shows an info note at the top. The stat cards, **CVE totals over time**, **Newly discovered CVEs**, and the security-team panels stay visible; charts that only describe the current CVE set, such as the severity distribution or the EPSS risk matrix, are hidden.

### Stat Cards

- **Total CVEs** links to the filtered **Vulnerabilities** list.
- **Fixable critical CVEs** jumps directly to critical CVEs with a known fix.
- **Escalations** shows active escalations and, when present, a subtitle for upcoming escalations.
- **Open risk acceptances** links to **Risk Acceptances** filtered to `requested`.
- **CISA KEV** and **Known ransomware campaign** count the current CVEs in your scope with that signal. They link to **Vulnerabilities** with the matching filter, so the number equals the list.
- **In remediation** counts the current CVEs with an `open` or `in_progress` remediation in a namespace where they are still reported.

### Highlight Sections

These action-first sections sit at the top of the dashboard.

- **Prioritized CVEs** shows CVEs manually prioritized by the security team.
- **High exploitation risk (EPSS)** highlights the CVEs with the highest exploit probability.
- **What to fix first** is a ranked, plain-language table of the most important CVEs for your team, ordered by security-team priority, fix availability, known ransomware campaign, CISA KEV, severity, and exploitation probability (EPSS). CVEs with an available fix rank higher because an image update resolves them directly. The list always applies the global CVSS and EPSS thresholds, even when "Show all CVEs" is enabled, so low-risk noise never pushes out actionable CVEs. A CVE that is not flagged and one whose signal is unknown rank the same. Each row shows the CVE, severity, EPSS, affected deployment count, and whether a fix is available. Open the CVE detail page for components and fix versions. When CVEs are visible but none qualifies, the card stays and says how many are below the global thresholds or have a requested or approved risk acceptance.

### Charts

- **EPSS Risk Matrix** plots each CVE as a point. The upper-right area represents the most urgent combination of severity and exploit probability. Hovering a point shows its CVSS, EPSS, and whether a fix is available in your scope.
- **Cluster Heatmap** compares clusters by severity distribution so you can spot hotspots quickly.
- **CVE Aging Distribution** groups CVEs by age based on `first_seen`, which helps identify long-running backlog.
- **CVE totals over time** is a real trend: it charts the number of visible CVEs per day (by severity) from a snapshot captured once a day, so a falling line means genuine progress. Stored days are never recalculated. Each snapshot counts the CVEs RHACS reported at capture time, without suppressed CVEs, but does not leave out remediated CVEs: a CVE whose remediation is completed but which RHACS still reports stays in the history while the current cards no longer count it, so the latest point can be higher than **Total CVEs**. Security team members and users with **Show all CVEs** see the counts without the CVSS and EPSS thresholds; other users see the counts with the global thresholds. History accrues from the day snapshots start being recorded; until at least two days exist the card shows a hint instead of a chart. For teams spanning multiple namespaces the same CVE may be counted once per namespace.
- **Newly discovered CVEs** groups the current CVEs by the week they were first seen, for the last 90 days, as stacked bars by severity. Weeks start on Monday, including empty weeks. It is not a fixed record of arrivals: a CVE that is remediated or suppressed later leaves its week. It answers "which open CVEs arrived recently", not "how big is the backlog" (use **CVE totals over time** for that).
- Both trend charts work with the keyboard: press **Tab** to focus the chart, then use the left and right arrow keys to move between dates. The tooltip shows the date and the counts per severity, and screen readers announce them.
- All three severity charts (**CVE totals over time**, **Newly discovered CVEs**, and the **CVE Discovery Timeline** on the image detail page) let you choose which severities are shown. Click a severity in the legend to hide it and click it again to show it. A hidden severity is struck through and shows a hollow swatch. The Y-axis rescales to the visible series, so a small series such as Critical stays readable when large Medium or Low series are hidden. Stacked charts stack only the visible series. The weekly bar chart's tooltip sums only those series and labels a partial sum **Total of visible series**; the area charts show no total. **Show all** restores every severity. Each chart keeps its selection while mounted, including when its data updates; reopening the chart or reloading resets it. When every severity is hidden, the chart shows a hint instead of an empty plot. An isolated severity with only zero values remains a chart. The legend buttons also work with **Tab**, **Enter**, and **Space**; all three charts support the arrow-key navigation described above.
- **Mean Time to Remediate by Severity** is a security-team audit metric and is shown only to `sec_team`. It averages the time from first-seen to resolution across completed, manually tracked remediations.
- **Risk Acceptance Pipeline** is visible only to `sec_team` and links directly to `requested`, `approved`, `rejected`, and `expired` views.

## CVE Triage Workflow

The normal workflow starts in **Vulnerabilities**.

1. Open **Vulnerabilities** and apply filters such as severity, fixability, EPSS, namespace, cluster, component, data source, or risk status.
2. Open a CVE detail page to review affected deployments, components, external references, escalation state, comments, and existing remediation or risk-acceptance records. The detail page follows the cluster and namespace selected in the sidebar: deployments, components, counts, and data sources only cover that scope. With no selection it covers every namespace you can see. If the CVE does not occur in the selected scope, the page says that the CVE was not found in the selected scope, unless you can see a remediation for it there (see below). Without a cluster or namespace selection, it reports the CVE as not found.
3. Decide on the handling path:
   - Fix it now: create a remediation in **Remediations** from the CVE detail page.
   - Accept the risk temporarily: create a request in **Risk Acceptances** from the same CVE context.
   - Raise urgency: if you are `sec_team`, add a manual priority so the CVE stays visible regardless of thresholds.

!!! tip
    Prioritized CVEs and CVEs with active risk acceptances stay visible even when they fall below the configured CVSS or EPSS thresholds.

**Show remediated** also lists CVEs no longer reported anywhere in your selected scope when a resolved (or legacy verified) remediation exists in a namespace and cluster you can see. These rows have a grey FIX badge and no affected deployment count or first-seen date. They bypass score thresholds and suppression; CVEs still reported below the thresholds are not considered fixed. Their links reopen the CVE detail page.

### Check the impact on one deployment

If the administrator has enabled the integration, select **Analyze with Lightspeed** on an affected deployment. Review the findings before you confirm. Opening the preview does not contact Lightspeed. The hub checks your access and the current findings again when you submit. The analysis covers all affected images of this deployment, not just the image in the selected row.

The hub sends CVE details, scores, package and fix versions and neutral image labels. The mapping to actual image names stays in the manager. Compare the RHACS findings with the separate AI assessment and verify its recommendations. A scan does not prove that the application uses a vulnerable code path or that it is reachable. No remediation or risk acceptance changes automatically.

Copy the result before closing if you need it later. Closing the dialog or changing scope discards the result and stops waiting for pending requests. This cannot recall data already sent. Retrying starts a new query. See [Lightspeed configuration and data handling](configuration.md#openshift-lightspeed-impact-analysis).

### Workflow status

The **Workflow Status** card on the CVE detail page judges the CVE for the cluster and namespace selected in the sidebar, or for every namespace you can see when nothing is selected. The **Resolved** step is only reached when every affected deployment listed for that scope is covered by an approved risk acceptance or a completed remediation (`resolved`, `wont_fix`, or legacy `verified`).

- Coverage can be mixed: some deployments covered by risk acceptances, others by remediations. Several approved risk acceptances add up.
- Each vulnerable image of a deployment counts on its own. A risk acceptance with scope `image` covers only that image; scope `deployment` covers all images of that deployment.
- While only some deployments are covered, the step shows **Partially covered** and the hint asks for a remediation or approved risk acceptance for the rest. A requested risk acceptance shows **Awaiting approval**, an `in_progress` remediation shows **In progress**.
- Open remediations, requested, rejected, or expired risk acceptances, and false-positive suppressions do not count as coverage. When an approved risk acceptance expires, its deployments count as uncovered again.
- The result depends on the scope: a CVE can be resolved for one namespace and still open for a wider selection.
- When RHACS no longer reports the CVE in the scope, the CVE counts as resolved once every remediation you can see for it there is completed.

### Data sources

RHACS gets vulnerability data from several feeds: Red Hat, OSV (language packages such as Go, npm, or Python), and the Linux distributions (Debian, Ubuntu, Alpine, Oracle Linux, and others). The same CVE is often reported by more than one feed, and the feeds do not always agree on how severe it is.

- The CVE detail page lists the **Data sources** behind a CVE. CVEs scanned before ACS 4.11.6 show the source as unknown until RHACS rescans the image.
- When a CVE has more than one source, the **Rating per data source** card shows each source's severity and CVSS score. The severity and CVSS shown for the CVE are the highest of these.
- Severity, CVSS, and EPSS are the same in every view and scope. RHACS stores them per image and only updates an image when it rescans it, so a cluster or namespace can still hold an older rating. RHACS Manager always uses the rating from the most recently scanned image. A changed rating appears within about 5 minutes after RHACS has rescanned at least one affected image.
- The **Data source** filter under **Advanced filters** limits the list to CVEs with at least one finding from that source. **Other** also includes sources this version of RHACS Manager does not know by name yet. It applies to all three views and to PDF, Excel, and CSV exports. The PDF lists it with the other active filters.

### CISA KEV and ransomware signals

RHACS 5 marks CVEs from the CISA Known Exploited Vulnerabilities (KEV) catalog and CVEs used in known ransomware campaigns. RHACS Manager shows them as **KEV** and **Ransomware** labels in the CVE list, the image and component views, and the dashboard lists. The CVE detail page states each signal as yes, not flagged, or unknown. Unknown means RHACS has no scan data for it yet; do not treat it as safe.

- The signals are labels only. They never change which CVEs are shown: the global CVSS and EPSS thresholds and your own filters apply to CISA KEV CVEs like to any other CVE.
- **CISA KEV only** and **Ransomware only** in the **Vulnerabilities** toolbar limit every view and the PDF, Excel, and CSV exports. With both, a CVE must carry both signals. CVEs with unknown signals never match.
- Exports contain a **CISA KEV** and a **Known ransomware campaign** column (Excel, CSV) or row (PDF) with yes, not flagged, or unknown.
- The signals do not change notifications, the weekly digest, escalations, alerts, subscriptions, or badges; those never read them. Nothing is prioritized or given a deadline automatically.
- If the signals are temporarily unavailable, these views show an error instead of incomplete results.

### Showing CVEs below the global thresholds

Non-security-team users only see CVEs that meet the global CVSS and EPSS thresholds. To look at everything in your namespaces, turn on **Show all CVEs** in the sidebar under the scope filter, or use the **Show all CVEs** link in the threshold notice on **Vulnerabilities** or the **Dashboard**.

- The switch is a per-user view setting. It lives in the page URL (`ignore_thresholds=1`) next to the cluster and namespace scope, so it stays on while you navigate and can be shared as a link. Nothing changes for other users.
- It never widens which namespaces you can see.
- It applies to the CVE list (all three views), the component roll-up, image details, exports, and the Dashboard, including the **CVE totals over time** chart.
- To look at a stricter set instead, keep the switch off and use the CVSS and EPSS filters in **Vulnerabilities**. With the switch on, those filters apply to the unfiltered set.
- Notifications, the weekly digest, escalations, and badges keep following the global thresholds.
- The security team does not see the switch because thresholds never apply to them. It is also hidden when no thresholds are configured.

### Views: by CVE, by image, by component

The toggle in the **Vulnerabilities** toolbar switches between three views of the same filtered CVE set:

- **By CVE** lists each CVE once with the key triage columns: severity, CVSS, EPSS, affected deployments, fixability, and first seen. The affected image count, publish date, and fix-available date are on the CVE detail page.
- **By Image** groups CVEs by container image ("update image, fix N CVEs"). The severity column shows the image's CVE counts as Critical / High / Medium / Low. It counts the same CVEs as the CVE view in the same scope: suppressed and fully remediated CVEs are left out there too.
- **By Component** answers "what do I change?". Each row is one installed component version, for example `openssl 3.0.7 (rhel:9)`, with the version to upgrade to and how many of its CVEs that upgrade fixes, across how many images and deployments. Expand a row to see its CVEs with their individual fix versions and the affected images.

In the component view:

- **Upgrade to** is the highest fix version across the component's fixable CVEs. Versions are compared as versions, not as text: `1.10` ranks above `1.9`, a final release ranks above its pre-release (`1.0` above `1.0rc1`), and an RPM epoch such as `1:` outranks any version without one.
- If a reported fix version cannot be compared as a version, the target is marked with **?** and the expanded row lists every reported fix version. Check those before upgrading.
- Components holding a prioritized CVE are always listed first, like prioritized CVEs in the CVE view.
- The component view applies the same filters and visibility rules as the CVE view. The summary line reports how many visible CVEs have no known component in the scanner data; those only appear in the CVE view.
- To see everything fixable in one deployment, click the deployment name in a CVE's affected-deployments table. It opens the component view filtered to exactly that deployment (by its ID, so same-named deployments in other namespaces are not included).

The image detail page shows the same component table for that image under **Vulnerable components**.

### CVE aliases

The security team can give a CVE familiar names, such as **Heartbleed**. Open the CVE detail page and select **Edit aliases**. Enter one name per line, then save. Remove a line to delete a name, or clear the field to remove all aliases. Cancel discards unsaved edits.

Each CVE supports up to 10 aliases of 80 characters each. Surrounding whitespace is removed, and duplicate names are collapsed without changing the first spelling. Names can use any script, but must not contain tabs, line breaks, other control characters, or invisible characters that change the text direction. Independently of the 10-name limit, one save accepts at most 100 nonempty alias entries, duplicates included. The same alias can identify several CVEs; editing one CVE does not change another.

Aliases apply across the organization and appear as badges beside CVE identifiers in lists, details, dashboard panels, and related workflows. All readers of those records can see the aliases, but only security-team members can edit them. Wildcard namespace access alone does not grant editing rights.

CVE searches also match aliases, ignoring case and allowing partial names. Existing namespace, score, and status filters still apply. Aliases remain saved after a CVE is remediated or disappears from scanner findings. Changes are recorded in the audit log.


## Risk Acceptance Lifecycle

Risk acceptances are requested from a specific CVE, not from a blank form on the list page.

The help icon on the **Actions** card of the CVE detail page sums up which option fits: a remediation when a fix is planned or in progress, a risk acceptance when the component is present but not exploitable or a compensating control exists, and a false positive when the scanner is wrong. In the risk acceptance form, **Insert template** fills an empty justification with headings for exploitability, compensating controls and follow-up.

1. Start from **Vulnerabilities** or the CVE detail page and choose **Request risk acceptance**.
2. Select the scope: `all`, `namespace`, `image`, or `deployment`. When the CVE affects exactly one of your namespaces, that namespace is preselected. Below the scope, the form shows whether the current selection is approved immediately or needs security-team review.
3. Submit the justification and, optionally, an expiry date.
4. Track the record on **Risk Acceptances**.
5. Scopes that stay within a single namespace are approved immediately. Scopes with mode `all` or spanning several namespaces are reviewed by `sec_team`, which approves or rejects them. A `sec_team` member can assign a reviewer from the same search dialog as `@` mentions; it only lists `sec_team` users.
6. If rejected or previously approved, the original creator can edit and resubmit it. The same rule applies on resubmission: a single-namespace scope is approved immediately, any other scope goes back to `requested`.
7. Approved requests expire automatically when `expires_at` is reached.

!!! warning
    Only `sec_team` can approve or reject risk acceptances that need review.

### Review emails for the security team

Every `sec_team` member gets an email when a risk acceptance needs review:

- **New request:** one email per request created with status `requested`. Requests that are approved immediately send no email.
- **Resubmission:** one email when the creator edits an approved or rejected request and it goes back to `requested`. A resubmission that is approved immediately sends no email.
- **Excel import:** one summary email per confirmed import that created at least one new `requested` record. It shows the requester and the number of new requests and links to the list of open requests. Previews, invalid rows, duplicates, and immediately approved rows never send an email.

The email names the CVE (single requests only), the requester, and links to the request. It never contains the justification or namespace names. It follows the email switch of the **Risk acceptances** row in **My settings** (on by default, independent of the in-app switch) and needs a valid email address on the account. Delivery is best effort and happens after the request is saved: a mail failure never blocks the request, and a failed send is not retried. These emails create no in-app notification. Only users with the `sec_team` role receive them, not all-namespace users.

### Scope Rules

- Scopes are validated against real affected deployments for that CVE.
- Active records are unique per `(cve_id, scope_key)`, so you cannot create a second requested or approved acceptance for the same normalized scope.
- A request with scope mode `all` is visible to any user who has at least one namespace.

## Platform responsibilities

In **Responsibilities**, the security team searches for a deployment, checks its cluster, namespace and StackRox ID, and selects only repositories managed by the platform team. For example, select the managed Grafana image and leave an application sidecar unchecked. Confirm the selection. Search for the deployment again to edit the selection. A tag or digest change preserves responsibility. A replacement deployment with a new ID needs confirmation. Missing images are flagged; saving an edit drops missing repositories.

To assign one image across many deployments, choose **Assign multiple deployments**:

1. Search for the repository, for example `grafana`, and pick the exact entry, such as `quay.io/grafana/grafana`. Similar repositories like `quay.io/grafana/grafana-agent` are separate entries and are never included.
2. The preview lists every current deployment running that repository, including images without CVEs. Filter by cluster and namespace. Deployments that already have this repository are shown as **Already assigned** and cannot be selected; **New** creates a rule, **Extend** adds the repository to an existing rule.
3. Nothing is selected at first. The header checkbox selects the current page, **Select all filtered matches** selects every match of the current filter. The selection survives page changes and is cleared when you choose another repository.
4. Check the summary, for example "284 new, 12 to extend, 31 already assigned", and confirm **Assign 296 deployments**.

You can confirm up to 2,000 deployments at a time. For larger sets, clear the selection and use the cluster or namespace filters to select smaller groups.

The assignment adds only the chosen repository to exactly the selected deployments. Other repositories of existing rules, such as a sidecar, stay untouched. Deployments that appear later are not adopted automatically. If the inventory or a rule changed since the preview, nothing is saved; reload the preview and confirm again.

The CVE list and exports show **Mixed** when visible findings include both teams. The detail page shows ownership per image. **Unknown** means responsibility could not be determined; reload before creating a remediation. An assignment never grants access. Existing namespace permissions, risk acceptance and escalation delivery still apply. Removing a rule preserves existing workflows, does not resolve them, and returns those images to the namespace team. Automatic closure waits until the CVE disappears from the whole cluster and namespace pair.

## Remediation Lifecycle

Remediations are tracked on **Remediations** and are always namespace-scoped.

1. Start from a CVE detail page and choose **Start remediation**.
2. Select affected namespace and responsibility combinations (or **Select all**) and set an optional assignee, target date, or notes. Each selected target gets a separate remediation. Existing targets are not offered again.
3. Assign, reassign, or unassign an `open` or `in_progress` remediation from its card or its row on **Remediations**. Assignees are picked in the same search dialog as `@` mentions. The new assignee gets an in-app notification (assigning yourself is silent). On **Remediations**, **Assigned to me** filters the list to your own work.
4. Use **Edit** on an `open` or `in_progress` remediation to change its notes or to move or remove its target date, for example when the date has been reached. A new date cannot be in the past. A date change notifies the creator and the assignee and is recorded in the audit log with the old and new date. A remediation with a future date or no date is no longer overdue. To change a closed remediation, reopen it first.
5. Move the remediation through the lifecycle: `open`, `in_progress`, `resolved`. `resolved` is the terminal success state.
6. If the work is intentionally not going to happen, use `wont_fix` and provide a reason. The reason is shown separately and your notes are kept. Reopening removes the reason from the card; the audit log retains it.
7. Reopen when needed:
   - `in_progress` can move back to `open`
   - `resolved` can move back to `in_progress` with **Reopen** on its card or list row
   - `wont_fix` can move back to `open`

!!! note
    Remediations are single-team daily work. The owning team resolves them itself; there is no sec-team verification step. The sec team audits remediation activity through the audit log and weekly digest. (`verified` remains a valid status only for historical records created before this change and can still be reopened.)

!!! note
    The scheduler can auto-mark an `open` or `in_progress` remediation as `resolved` if StackRox no longer reports that CVE in the namespace's deployments. Automatically resolved items are labelled as such on their card and list row, and their notes stay unchanged.

### Revisiting a fixed CVE

After a fix, StackRox no longer reports the CVE in your namespaces. As long as you can see a remediation for the CVE (any status, in a namespace you can currently see), its detail page stays reachable, for example from **Remediations** or **My comments**. A banner says the CVE no longer affects your namespaces. The page shows the CVE's own facts (severity, CVSS, EPSS, publication date, description, references), your remediations, and the comments, and you can keep commenting. Deployments, components, and counts are empty, and requesting a risk acceptance or a false positive is not offered. If StackRox has no data for the CVE at all, only the CVE ID, the external links, remediations, and comments are shown. If you lose access to the namespace, the page is not found again.

## False Positive Suppression

The **False Positives** page manages suppression rules for CVEs that are incorrectly reported by the scanner. A common case is when RHACS misidentifies a component version — for example, Grafana's internal Go module version `v0.0.0-*` being treated as the actual Grafana version, causing dozens of false CVE matches.

### Suppression Rule Types

| Type | Matches on | Use case |
|------|-----------|----------|
| **Component** | Component name + optional version pattern, always in every namespace | A misidentified component produces many false CVEs (e.g., `github.com/grafana/grafana` at `v0.0.0-*`) |
| **CVE** | Single CVE ID, either globally or only in selected namespaces | One-off false positive for a specific CVE, or a CVE that does not apply to some namespaces only |

### Creating a Suppression Rule

1. Open **False Positives** from the sidebar.
2. Click **Create Rule** and select the rule type.
3. For **Component** rules:
     - Enter the component name exactly as shown in the CVE detail's component list (e.g., `github.com/grafana/grafana`).
     - Optionally enter a version pattern using glob syntax (e.g., `v0.0.0-*` to match all pseudo-versions). Leave empty to suppress all versions.
4. For **CVE** rules:
     - Enter the CVE ID (e.g., `CVE-2024-12345`).
     - Choose the scope: **Global (all namespaces)** or **Specific namespaces**. Namespaces are picked when you create the rule from the CVE detail page, which offers only the affected namespaces you can see. The **False Positives** page itself creates global CVE rules.
5. Provide a reason explaining why this is a false positive (minimum 10 characters).
6. Optionally add a reference URL linking to the upstream issue (e.g., a GitHub issue confirming the version misidentification).
7. Submit the rule.

### Review Workflow

- **Team members** create rules in `requested` status. The security team must approve before suppression takes effect, even when the rule is scoped to a single namespace (unlike risk acceptances, which are approved immediately in that case).
- **Security team** creates rules directly in `approved` status, with immediate suppression effect.
- Approved rules suppress matched CVEs from the default CVE list and dashboard counts.
- Rejected rules have no effect and are kept for audit purposes.

### Visibility of Suppressed CVEs

- By default, suppressed CVEs are **hidden** from the CVE list and excluded from dashboard statistics.
- A CVE rule with scope **Global** hides the CVE for everyone. A namespace-scoped CVE rule only applies in its selected namespaces: the CVE disappears from your list only when every namespace where you see it is covered by a rule, otherwise it stays listed.
- A component rule is not limited to namespaces, but it only matches where the named component (and version pattern) is actually installed. The CVE is hidden from your list when a matching component appears in your namespaces; someone who only sees a different, non-matching version still sees the CVE.
- The CVE list supports a `show_suppressed` toggle to reveal suppressed CVEs with a visual indicator.
- CVEs with a pending suppression request (status `requested`) are **not** hidden but are marked with a "FP Requested" label.

### Interaction with Other Features

- Suppression is independent from risk acceptance — a CVE can have both.
- Approved rules also stop escalations, escalation warnings, and new-CVE alerts in the namespaces they cover. Upcoming escalations only list a CVE while at least one namespace in scope is not covered.
- Component-level rules are especially powerful: one rule for `github.com/grafana/grafana` at `v0.0.0-*` eliminates all false positives from that misidentification in a single action.
- When the upstream issue is fixed (e.g., RHACS or the component corrects its version reporting), the security team can delete the rule and the CVEs will reappear automatically.

!!! tip
    Use component-level rules for systematic version misidentification issues. Reserve CVE-level rules for isolated false positives that don't share a common component pattern.

!!! note
    Component rules always apply in every namespace, because a misidentified component is a scanner error that affects everyone equally. CVE rules default to global but can be limited to specific namespaces; those targets are validated against the CVE's affected deployments in namespaces you can see. There is at most one active rule per CVE and scope.

## Escalations

The **Escalations** page shows both active escalations and upcoming ones.

CVE details also show the current level, triggered time and next level with its deadline for each visible affected cluster/namespace pair. Deadlines use that pair's earliest deployment `first_seen` and the CVE's fix availability date. Approved risk acceptance stops escalation for the CVE; approved false-positive rules stop it at covered locations. A remediation documents planned work but never pauses escalation. Its create form shows the earliest next escalation in your selected namespaces and warns if your target date is later.

Cases and warning records are removed when RHACS no longer reports the CVE at that exact cluster/namespace, even if another location remains affected. The existing threshold cleanup also applies. An empty location read skips location cleanup; a failed read skips cleanup entirely. Comments survive closure.

The active list shows severity, EPSS and the remediation of each case (status, assignee, due date). Use the **Remediation** filter to list only cases with or without a remediation. Scores are CVE-level values; if RHACS cannot be read, the list still loads and the score columns stay empty.

- Escalation rules are configured in **Settings**.
- Each rule combines a minimum severity threshold with an EPSS threshold and three deadlines.
- A CVE is eligible for a rule when both the severity threshold and the EPSS threshold are met. A threshold of `0` imposes no constraint.
- Levels are:
  - Level 1: user notification
  - Level 2: user and security notification
  - Level 3: management escalation
- The warning period comes from `escalation_warning_days`. It drives both the upcoming-escalation preview and a pre-escalation warning email: when a CVE is within that many days of reaching a level it has not yet hit, the namespace contact (or `DEFAULT_ESCALATION_EMAIL`/`MANAGEMENT_EMAIL` fallback) is emailed once per `(CVE, level, namespace, cluster)`.

!!! note
    CVEs with approved risk acceptances are skipped during escalation checks. Namespaces where an approved suppression rule hides the CVE do not escalate either.

### The active escalation queue

The **active** list is an action queue. It shows one row per current case, that is
the **highest level reached** per CVE, cluster, and namespace. Lower levels stay in
the history but are collapsed away here so the list is not repetitive.

- Filter by CVE, level, escalation-email status, and (security team) contact status.
  Upcoming escalations filter by CVE, level, severity, and how soon they escalate
  (within 1, 3, 7, or 14 days). Filters and the page are stored in the URL.
- The cluster/namespace scope from the sidebar applies to both lists.

**Contact tracking (security team only).** Each active row is either **Needs action**
or **Contacted**. The queue defaults to **Needs action**. Expand a row to write a note
and record contact; `@mentions` notify those users. Recording contact:

- marks the case **Contacted** and removes it from the default queue;
- adds a normal comment to the CVE discussion (visible to everyone), with an
  escalation context label shown only to the security team;
- writes an audit entry that never copies the note text.

If a **higher** level later triggers for the same case, it appears as a fresh
**Needs action** row: an earlier level's contact note does not count for it.
Deleting the last note on a case returns it to **Needs action**. When nothing needs
action but contacted cases are hidden, the queue shows an all-caught-up summary with
the hidden count. Regular users see the same current rows without the contact
controls or status column.

## Comments and @mentions

CVE, escalation-contact, and risk-acceptance comments support `@[username]`
mentions. Each newly-mentioned user gets an in-app notification and, best-effort,
an email.

- **Picking a user.** A hint below every comment field explains how to mention
  someone. Typing `@` (at the start or after a space) opens a centered
  search dialog. Only users picked from that dialog are mentioned; typing a name
  by hand notifies nobody. Type a name or username, move through the results with
  **Tab** / **Shift+Tab** (or the arrow keys), press **Enter** to insert the
  selected user, or **Esc** to cancel and keep the plain `@`.
- **Case-insensitive.** `@[Alice]` and `@[alice]` resolve to the same account.
  Usernames are globally unique regardless of case, so a mention maps to exactly
  one user.
- **Who is notified.** The comment author, unknown usernames, and duplicate
  mentions are ignored. A single comment may mention at most **20** distinct
  recipients; beyond that the comment is rejected.
- **Edits.** Editing a comment notifies only mentions that were **not** already
  present in the previous text. Case-only changes and unrelated edits notify
  nobody. Removing and later re-adding a mention notifies again.
- **Email content.** Mention emails name the author, the workflow context, and a
  direct link to the comment. They intentionally **omit the comment text**,
  because the recipient's namespace access cannot be verified when the mail is
  sent.
- **Best-effort delivery.** Emails are sent after the comment is saved. There is
  no retry, delivery log, or opt-out: a syntactically invalid stored address (or
  an SMTP failure) leaves the in-app notification intact but silently skips that
  one email. A successful comment is never blocked by mail problems.
- **Where the address comes from.** In spoke mode the address is the OpenShift
  Identity `extra.email` set by your identity provider. Users whose provider
  sends no email keep a placeholder address and receive in-app notifications only.
- **Risk-acceptance overlap.** If a sec-team comment on a risk acceptance
  explicitly mentions the acceptance's creator, the creator receives only the
  mention notification and email, not a second general "new comment" notice.

### My comments

**My comments** in the sidebar lists every discussion you commented in: CVE
threads, risk acceptances and (sec team) escalation contacts. Each discussion
appears once, with your latest comment, how many comments you wrote, and how
many replies from others arrived since your latest comment. Discussions with the
newest activity come first; **Only with new replies** narrows the list.

- **Open** jumps to your latest comment on the CVE or risk-acceptance page.
- **Expand** shows the whole discussion inline. This still works when the CVE no
  longer affects any deployment in your namespaces and the CVE page is not
  reachable (no visible remediation for it): the discussion stays readable here.
- If you lost access to a risk acceptance, only your own comment is shown. No
  replies or reply counts are revealed.
- Replying to your own comment resets the "new" counter for that discussion.

## Badges

The **SVG Badges** page creates public badge URLs that render without authentication.

### Creating a Badge

- Leave namespace and cluster empty for a general badge.
- Set namespace and cluster for a namespace-specific badge.
- For ordinary team members, a badge without an explicit namespace stores the user's current namespace list as a fixed scope.
- For wildcard all-namespace users, a badge without an explicit namespace remains dynamic and covers all namespaces.

### Embedding

=== "Markdown"

    ```md
    ![CVE Badge](https://example.invalid/api/badges/<token>/status.svg)
    ```

=== "HTML"

    ```html
    <img src="https://example.invalid/api/badges/<token>/status.svg" alt="CVE Badge">
    ```

The frontend can copy either the raw badge URL or a ready-made Markdown snippet.

!!! tip
    On OpenShift, set `BADGE_BASE_URL` to the hub API route so external badge consumers can fetch the SVG without passing through the frontend route and its oauth-proxy.

## Notifications and Weekly Digest

Notifications appear in the bell menu and are stored per user.

- The API returns the latest 50 notifications.
- Unread counts refresh in the UI every 30 seconds.
- Notification titles and messages appear in the current UI language (German or English). Notifications created before this feature keep their original German text.
- Each notification has a trash action to permanently delete it, and the drawer header offers **Clear all**. Clear all requires an inline confirmation and permanently removes every stored notification for you, not only the newest 50 shown. Deletion is permanent with no undo; it never touches the underlying business records, sent email, weekly digests, or audit history, and only ever affects your own notifications.
- The weekly digest is sent to the configured management email on the configured weekday.
- Risk-acceptance creators also receive email when `sec_team` comments on or reviews their request (can be turned off, see below).
- `sec_team` members receive email when a risk acceptance is requested or resubmitted for review, and one summary per confirmed Excel import with new requests (same switch, see [Review emails for the security team](#review-emails-for-the-security-team)).
- Overdue remediations and expiring risk acceptances also create notifications.
- Most of these can also reach you by email, see [Notification summary email](#notification-summary-email-opt-in) below.

### Team notifications

- **New relevant CVEs:** once a day, team members get an in-app notification when a CVE newly becomes visible in one of their namespaces: it crosses the configured CVSS/EPSS thresholds, first appears there, or is prioritized by the security team. CVEs hidden in that namespace by a suppression rule do not alert. Prioritizations and threshold crossings follow their own preference category; more than 10 of one kind at once arrive as one summary. The first run after installation only records the current state and notifies nobody.
- **Weekly team digest (opt-in):** on the digest weekday, an email with counts for your namespaces: new fixable CVEs, critical fixable CVEs, available component upgrades, overdue and due remediations, remediations assigned to you, and risk acceptances expiring within 14 days. It links into the app and never names CVEs or components. It is only sent when at least one of these counts is not zero.
- **CVE alert summary email (opt-in):** three switches in **My settings** feed four lines. **Alert email: critical CVEs** covers CVEs newly rated critical, including severity raises, and critical CVEs that now have a fix available. The email switches of the **Prioritizations** and **New relevant CVEs** rows add newly prioritized CVEs and new relevant CVEs (newly above the thresholds regardless of severity). A CVE can count in both a critical and the relevant line. The check runs with the daily alert job. All conditions you opted into share **one summary email per day at most**, however many CVEs are new; it holds counts and links only and never names CVEs, components, or namespaces. A CVE in several of your namespaces counts once. Security-team and all-namespace users can opt in too; their summary counts all namespaces. The conditions follow the global CVSS/EPSS thresholds and suppression rules like the in-app alerts, so critical CVEs below the thresholds are not counted. Delivery is best effort: if sending fails, that day's email is not retried.
- All of these go only to users who signed in within the last 30 days (configurable with `TEAM_NOTIFICATION_ACTIVE_DAYS`), based on the namespaces seen at that sign-in. If you have since lost access to a namespace, alerts only about it are hidden, and alerts that also cover other namespaces no longer name it.

### Notification summary email (opt-in)

Events that otherwise only appear in the app can be summarized in **one email per day at most**, sent after the morning jobs. Turn it on per category in **My settings**; everything is off by default. The email holds counts and links only and never names CVEs, namespaces, components, or authors.

| Switch | Counted |
| --- | --- |
| Remediations | Remediations assigned to you, status changes, changed target dates, overdue remediations |
| Suppression rules | New requests, decisions on your rules |
| Escalations | New escalations (security team) |
| Risk acceptances: reviews, comments, expiry | Reviews assigned to you, team comments to the security team, your own acceptances expiring within 7 days |

- Overdue remediations and expiring risk acceptances are counted live, so they appear every day until they are resolved or have expired. Overdue remediations only count in namespaces you could see at your last sign-in, unless you can see all namespaces.
- The setting is independent of the in-app switch: you can turn in-app notifications off and keep the email.
- Only users who signed in within the last 30 days receive it (`TEAM_NOTIFICATION_ACTIVE_DAYS`). Delivery is best effort: a failed send is not retried.
- Prioritizations are not part of this email: the email switch of the **Prioritizations** row belongs to the **CVE alert summary email**. It counts CVEs with an affected deployment that are not suppressed.

### CVE subscriptions (Abonnieren)

Use **Abonnieren** / **Subscribe** in the header of a CVE detail page to follow that CVE. You can subscribe to any CVE that affects a deployment you can see; **Abonniert** / **Subscribed** turns it off again. In the CVE list, a bell icon marks your subscriptions and the **Nur abonnierte** / **Subscribed only** filter shows only them. The filter keeps the global CVSS/EPSS thresholds, so subscribed CVEs below them only appear with **Show all CVEs**.

You get an in-app notification when:

- someone else comments on the CVE (if you are @mentioned in that comment, you get only the mention),
- the security team prioritizes it, changes the priority level, or removes it,
- a risk acceptance for it is requested, approved, rejected, expires, or is deleted,
- a remediation for it is created or changes status (also when it is resolved automatically),
- it escalates in a namespace,
- its severity or CVSS changes, or its EPSS moves by 5 percentage points or more since the last notification, or crosses the global EPSS threshold,
- a component in one of your namespaces gets a fix,
- new images in your namespaces are affected, or it is no longer reported in one of your namespaces.

Workflow events notify immediately. StackRox data (scores, fixes, images) is checked every hour; more than 10 changes in one check arrive as one summary. Changes to your own access (a namespace added to or removed from your visibility) never count as changes. Notifications only name namespaces you can still see, and are hidden when you lost access to all namespaces they are about. Your own actions do not notify you.

The **Subscribed CVEs** category in **My settings** turns the in-app notifications off and opts into a **daily summary email** (off by default). The email holds counts and one link only and never names CVEs, namespaces, images, or authors. You get at most one per day, only while you signed in within the last 30 days, and a failed send is not retried. Each user can follow up to 500 CVEs.

### My settings

Open **My settings** from the sliders icon in the masthead to choose, per category, whether you get in-app notifications and emails, and to opt into the weekly team digest, the CVE alert summary email conditions, and the notification summary email. Mentions (`@name`) are always delivered in the app and cannot be turned off; the mention email needs a valid email address on your account.

## ACS activity console

The terminal icon in the masthead opens the **ACS activity** console, a read-only panel at the bottom of the page. It shows recent ACS changes in your scope and keeps updating while it is open. It always starts closed when the page loads, and it stays open while you move between pages. The console looks like a terminal, green text on black in both the light and dark theme; only a delayed collection (amber) and a connection problem (red) use other colors. A cursor at the end of the log blinks while the console is live and stays solid while it is paused or waiting.

Each row shows when the change was observed, a symbol and label for what happened, the cluster and namespace, and the affected deployment or image. For scans, the image name comes first, followed by the counts and the ACS scan time:

| Symbol | Label | Meaning |
| --- | --- | --- |
| `+` | Deployment new | A deployment appeared |
| `−` | Deployment gone | A deployment is no longer present |
| `~` | Images changed | The images of a deployment changed (added and removed images are listed) |
| `◆` | Scan completed | ACS finished a first or newer scan of an image used in this namespace (with CVE, fixable CVE and component counts and the ACS scan time) |
| `◇` | Scan result changed | The counts of an existing scan changed without a newer scan time |

- **Scope:** you see events only for namespace and cluster pairs you can access right now. The sidebar cluster and namespace selection narrows the console; rows then show only the part of the location that still varies (no location column when both are selected). Security-team and all-namespace users see all pairs. CVSS/EPSS thresholds do not apply: these are operational events, not a vulnerability list. Events of a deleted deployment stay visible as long as you can access its namespace.
- **Freshness:** the question mark next to the status explains this in the console. ACS is sampled about every 10 seconds and an open console asks for new events every 5 seconds, so changes normally appear within about 15 seconds.
- **History:** opening the console shows the newest 100 events from the last 24 hours, oldest first. The console keeps at most 500 rows and says so when older rows were dropped.
- **Controls:** **Pause** stops updates and keeps the rows; **Resume** catches up. **Clear display** empties your view and then shows only new events; it never deletes anything for others. Closing the console stops all updates and the next opening starts again with recent history. Updates also stop while the browser tab is hidden.
- **Status:** **Live** means the last collection is at most 30 seconds old; **Collection delayed** means the background collection has not succeeded recently; **Waiting for first collection** appears after installation. **Connection problem** means the app could not load new events; the console retries on its own.
- **Limits:** the console compares ACS snapshots. Several changes between two samples can appear as one entry, so it is not a complete change log or scan audit trail. History starts with the first collection after installation; earlier changes are never shown. An image newly added to a namespace does not produce a scan entry there, the image change entry covers it.

## FAQ

**FAQ** is the last item in the sidebar, under **Help**, for every user. It answers common questions about visibility, ratings, risk acceptances, remediations, escalations, notifications, and badges.

- The search box filters questions and answers in the current UI language. Every word you type must appear in an entry (case does not matter). Matching entries open automatically and the matched words are highlighted.
- The search is stored in the page URL (`?q=`), so you can share a link to a filtered FAQ. The sidebar cluster and namespace selection stays in the URL as well.
- The FAQ content ships with each release (German and English) and cannot be edited in the app.

## What's new?

The sidebar footer shows the running version next to a **What's new?** link. It opens the release notes of that version, with earlier releases collapsed below. A dot on the link marks a release whose notes you have not opened yet; it disappears once you open them. This is remembered per browser, so a new browser or cleared site data shows the dot again. The release notes ship with each release (German and English).

## Practical Differences Between Roles

### `team_member`

- Can see CVEs, escalations, badges, remediations, risk acceptances, and suppression rules in allowed namespaces.
- Can request or edit their own risk acceptances and suppression rules. Single-namespace risk acceptances take effect immediately (auto-approved).
- Can create badges and manage remediations end to end, including resolving them.
- Cannot approve multi-team risk acceptances or suppression rules, or edit global settings.

### `sec_team` (auditor)

- Sees all namespaces.
- Reviews the **Audit Log** and the weekly digest; this is the primary way the sec team stays aware of single-team daily work.
- Approves or rejects multi-team risk acceptances (`all` or multiple namespaces) and suppression rules.
- Can edit thresholds, escalation rules, and digest settings in **Settings**.
- Manages priorities.
- Can delete suppression rules.
- Does not verify remediations and is not notified per remediation event; those are single-team responsibilities.

### Wildcard all-namespace user

- Sees all namespaces because the spoke grants wildcard namespace scope.
- Stays a `team_member`.
- Can create badges across the fleet, but still cannot perform `sec_team` actions.
