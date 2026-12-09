---
name: RHACS CVE Manager
description: Self-service CVE triage desk that lives beside the OpenShift Console.
colors:
  brand-blue: "#0066cc"
  nav-accent-blue: "#2b9af3"
  severity-critical: "#a30000"
  severity-important: "#c9190b"
  severity-moderate: "#ec7a08"
  severity-low: "#0066cc"
  severity-unknown: "#8a8d90"
  epss-gold: "#f0ab00"
  fixable-green: "#1e8f19"
  escalation-deep: "#7d1007"
  console-ink: "#1b1d21"
  console-rule: "#3c3f42"
  canvas-gray: "#f0f0f0"
  surface-white: "#ffffff"
  rule-light: "#d2d2d2"
  text-strong: "#151515"
  text-nav-light: "#4f5255"
  text-nav-dark: "#c7c7c7"
  text-section-title-light: "#6a6e73"
  terminal-black: "#000000"
  terminal-green: "#4ade80"
  terminal-bright: "#86efac"
  terminal-muted: "#7da88a"
typography:
  headline:
    fontFamily: "Red Hat Display, Helvetica, Arial, sans-serif"
    fontSize: "1.5rem"
    fontWeight: 400
    lineHeight: 1.3
  title:
    fontFamily: "Red Hat Display, Helvetica, Arial, sans-serif"
    fontSize: "1.125rem"
    fontWeight: 400
    lineHeight: 1.3
  stat:
    fontFamily: "Red Hat Text, Helvetica, Arial, sans-serif"
    fontSize: "28px"
    fontWeight: 700
    lineHeight: 1.2
  body:
    fontFamily: "Red Hat Text, Helvetica, Arial, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.5
  label:
    fontFamily: "Red Hat Text, Helvetica, Arial, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 400
    lineHeight: 1.5
  nav-section:
    fontFamily: "Red Hat Text, Helvetica, Arial, sans-serif"
    fontSize: "11px"
    fontWeight: 600
    letterSpacing: "0.05em"
  mono:
    fontFamily: "Red Hat Mono, Liberation Mono, Consolas, monospace"
    fontSize: "0.75rem"
    fontWeight: 400
    lineHeight: 1.5
rounded:
  tag: "3px"
  small: "6px"
  medium: "16px"
  large: "24px"
  pill: "999px"
spacing:
  xs: "0.25rem"
  sm: "0.5rem"
  md: "1rem"
  lg: "1.5rem"
  xl: "2rem"
  2xl: "3rem"
components:
  button-primary:
    backgroundColor: "{colors.brand-blue}"
    textColor: "{colors.surface-white}"
    rounded: "{rounded.pill}"
    padding: "0.5rem 1rem"
  masthead:
    backgroundColor: "{colors.console-ink}"
    textColor: "{colors.surface-white}"
  nav-link-light:
    textColor: "{colors.text-nav-light}"
    padding: "0.5rem 1rem"
  nav-link-dark:
    textColor: "{colors.text-nav-dark}"
    padding: "0.5rem 1rem"
  stat-card:
    backgroundColor: "{colors.surface-white}"
    typography: "{typography.stat}"
    rounded: "{rounded.medium}"
    padding: "1rem"
  severity-label:
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
    padding: "0 0.5rem"
  prio-tag:
    textColor: "{colors.severity-moderate}"
    rounded: "{rounded.tag}"
    padding: "2px 8px"
  activity-console:
    backgroundColor: "{colors.terminal-black}"
    textColor: "{colors.terminal-green}"
    typography: "{typography.mono}"
---

# Design System: RHACS CVE Manager

## Overview

**Creative North Star: "The Triage Desk"**

A work surface sorted by urgency. Everything on it is quiet by default: neutral canvas, white sheets, dark Console chrome, PatternFly's own type and controls. Color is the one thing that is not quiet, and it is spent almost entirely on risk. A user lands, looks for red and orange, and knows what to do next without reading a paragraph.

The desk sits beside the OpenShift Console, not on top of it. The masthead is the Console's deep ink, the active nav item carries the Console's left blue bar, and every control is stock PatternFly 6. Someone who lives in the Console should never feel they changed tools; the only things that feel new are the severity signal and the black-and-green activity terminal docked on the right, which is the sanctioned signature of the product.

Density is operational, not editorial: tables and stat grids first, prose only where a rule needs explaining. Both light and dark themes are first-class; every override in the theme is written for both.

**Key Characteristics:**
- Stock PatternFly 6 components, skinned toward the OpenShift Console, never replaced.
- Color reserved for risk: severity, EPSS, fixability, escalation level, and workflow status.
- Urgency surfaces carry a 4px left-border accent; nothing else gets decorative edges.
- Dark Console masthead in both themes; sidebar follows the theme.
- One deliberate departure: the black/green activity terminal, confined to its drawer.

## Colors

A neutral Console shell with a single brand blue, and a risk spectrum (deep red to gray) that does almost all of the visual talking.

### Primary
- **Console Blue** (brand-blue): primary buttons, links, the notification button, "info" stat accents, and the `low` severity. PatternFly's own primary; never re-tinted.
- **Signal Blue** (nav-accent-blue): only the 3px left bar on the current nav item. Brighter than Console Blue so it reads on the dark sidebar.

### Secondary (risk spectrum)
- **Oxide Red** (severity-critical): critical severity in tables and labels.
- **Alarm Red** (severity-important): important severity, the "danger" stat accent, rejected status, unfixable, escalation level 2, critical priority, and critical in charts.
- **Ember Orange** (severity-moderate): moderate severity, the "warning" stat accent, escalation level 1, and the priority alert card edge and PRIO tag.
- **EPSS Gold** (epss-gold): the high-EPSS alert card edge and moderate in charts. Means "likely to be exploited", not "severe".
- **Escalation Maroon** (escalation-deep): escalation level 3 only.
- **Fix Green** (fixable-green): fixable, approved, and the "success" stat accent. Green means "a path exists", never decoration.
- **Unknown Gray** (severity-unknown): unknown severity and expired status.

### Neutral
- **Console Ink** (console-ink): masthead in both themes; sidebar in dark theme.
- **Console Rule** (console-rule): hairline under the masthead and beside the dark sidebar; loading-bar track.
- **Canvas Gray** (canvas-gray): light-theme page canvas, light sidebar, and table header rows.
- **Sheet White** (surface-white): light-theme page sections and cards.
- **Light Rule** (rule-light): light-theme sidebar border.
- **Ink Text** (text-strong), **Nav Gray** (text-nav-light), **Nav Silver** (text-nav-dark), **Section Gray** (text-section-title-light): nav and heading text per theme. Body text uses PatternFly's regular and subtle text tokens.

### Terminal (activity console only)
- **Terminal Black** (terminal-black), **Phosphor Green** (terminal-green), **Bright Phosphor** (terminal-bright), **Dim Phosphor** (terminal-muted): a fixed palette in both app themes. Warning and error inside the console use amber `#fbbf24` and coral `#f87171`.

### Named Rules
**The Risk Owns Color Rule.** Saturated color means risk or workflow state. A new element that is colored but not about severity, EPSS, fixability, escalation, or status is wrong.

**The Tokens First Rule.** New work uses PatternFly `--pf-t--global--*` tokens (or a PF `Label` color) wherever one exists. The hex values above document what ships today; treat them as legacy to migrate, not as a palette to extend. Never add a new hard-coded hex.

**The Gold Is Not Orange Rule.** EPSS Gold and Ember Orange stay distinct: gold signals exploit likelihood, orange signals severity or priority. Don't swap them for variety.

## Typography

**Display Font:** Red Hat Display (with Helvetica, Arial)
**Body Font:** Red Hat Text (with Helvetica, Arial)
**Label/Mono Font:** Red Hat Mono (with Liberation Mono, Consolas)

**Character:** The Console's own family, used exactly as PatternFly ships it. No custom font loading, no display flourishes; hierarchy comes from size and weight steps, not from a second personality.

### Hierarchy
- **Headline** (400, 1.5rem, 1.3): page titles ("Dashboard", "Vulnerabilities").
- **Title** (400, 1.125rem, 1.3): card titles ("What to fix first", chart cards).
- **Stat** (700, 28px, 1.2): the big number in a stat card, colored by its accent; its 13px label sits 4px below.
- **Body** (400, 0.875rem, 1.5): table cells, descriptions, form text. PatternFly's default body size.
- **Label** (400, 0.75rem): severity/EPSS labels, captions, helper text.
- **Nav Section** (600, 11px, 0.05em, uppercase): sidebar group titles ("GENERAL", "ADMIN", "SCOPE").
- **Mono** (400, 0.75rem): CVE ids in dense contexts, image digests, the activity console.

### Named Rules
**The CVE Id Rule.** A CVE id is always set in bold body or mono, never truncated mid-id, and never colored by severity; the adjacent label carries the color.

## Layout

PatternFly `Page` with masthead, collapsible sidebar, and a main area that scrolls inside the activity-console drawer content, not the page. Light theme: Canvas Gray page with Sheet White sections; dark theme: PatternFly's dark surfaces. Content is centered at 1400px max on screens 1600px and wider. `scrollbar-gutter: stable` prevents layout shift.

Dashboard: urgency alerts first (full width), then stat cards in a two-column PatternFly grid, then ranked tables and charts. Lists: toolbar of filters, then a sticky-header compact table with clickable rows. Spacing follows PatternFly's spacer scale (0.25 / 0.5 / 1 / 1.5 / 2 / 3rem); regular cards pad 1.5rem, compact stat cards 1rem.

**The Urgency First Rule.** On any overview, the thing that needs action (priority CVEs, high-EPSS CVEs, fixable criticals) sits above the counts that describe the situation.

## Elevation & Depth

Mostly flat with tonal layering: canvas below, white sheets above, Console Ink chrome around. Cards carry one soft ambient shadow and no border; hover deepens it slightly. Tables get a row hover tint instead of a lift.

### Shadow Vocabulary
- **Card rest** (`box-shadow: 0 1px 4px rgba(0, 0, 0, 0.10)`): every PatternFly card.
- **Card hover** (`box-shadow: 0 4px 12px rgba(0, 0, 0, 0.12)`): pointer hover only, inside `prefers-reduced-motion: no-preference`.

### Named Rules
**The No Floating Panels Rule.** Depth never exceeds card hover. Modals and menus use PatternFly's own elevation; nothing custom floats.

## Shapes

PatternFly 6's rounded geometry as shipped: 16px card corners, pill-shaped buttons and labels, 6px small radius for inputs and menus. The one sharp form is the 4px left-border accent on stat and alert cards, plus the 3px PRIO tag radius. The current nav item is a flat bar, not a pill.

## Components

### Buttons
- **Shape:** pill (999px), PatternFly default.
- **Primary:** Console Blue fill, white text. Used sparingly; most actions are secondary or plain.
- **Masthead buttons:** plain icon buttons in Nav Silver `#e0e0e0`, white on hover with a 10% white wash.
- **Hover / Focus:** PatternFly's own states; never override focus rings.

### Labels (signature)
- **Style:** PatternFly `Label`, compact, pill. Severity maps to `red`/`orange`/`yellow`/`blue`/`grey`; remediation status maps open=blue, in_progress=orange, resolved=green, wont_fix=grey.
- **Usage:** a CVE chip is "id + severity label + EPSS percent label", inside an outlined container whose border takes the alert's accent.

### Cards / Containers
- **Corner Style:** 16px.
- **Background:** Sheet White (light) / PF dark surface.
- **Shadow Strategy:** Card rest, Card hover (see Elevation).
- **Border:** none, except the urgency accent below.
- **Internal Padding:** 1.5rem.

### Stat Cards (signature)
- Compact PatternFly card, content centered vertically. Big Stat number tinted with the accent, 13px label underneath in subtle text (regular text in dark theme for contrast), optional 11px orange subtitle ("5 upcoming").
- 4px left border: danger (Alarm Red), warning (Ember Orange), success (Fix Green), info (Console Blue), neutral (PF default border).
- Whole card is the drilldown link into the filtered list.

### Alert Cards
- **Priority CVEs:** 4px Ember Orange left edge, PRIO tag (10px, 700, uppercase, 0.5px tracking, orange text on 20% orange, 3px radius).
- **High EPSS:** 4px EPSS Gold left edge, warning icon in the title.

### Inputs / Fields
- PatternFly text inputs, selects, and menu toggles unchanged. In the sidebar, menu toggles use Nav Gray (light) / Nav Silver (dark), hover to full contrast.

### Tables
- Compact PatternFly tables, sticky header (z-index above content), header row Canvas Gray in light theme and transparent in dark.
- Row hover tint from PF secondary-hover background; clickable rows use a pointer cursor.

### Navigation
- **Masthead:** Console Ink in both themes, 1px Console Rule underline, shield logo and product name left, user, language, theme, help, console toggle, notifications, and logout right. A 6px loading bar runs along its bottom edge.
- **Sidebar:** dark Console Ink (dark theme) or Canvas Gray (light theme), scope selectors on top, uppercase Nav Section titles. Current item: 3px Signal Blue left bar, 600 weight, blue wash (22%).

### Activity Console (signature)
- Right-docked resizable drawer, terminal look in both themes: Terminal Black, Phosphor Green text, Red Hat Mono at 0.75rem, outlined controls in dim green, "jump to latest" as a filled bright green button. Status badges use local colors, never PatternFly label colors.

### Motion
- Page sections fade and slide in (0.25s ease-out); grid children stagger by 30ms up to the ninth. Cards lift on hover (0.15s). All of it sits inside `prefers-reduced-motion: no-preference`; skeleton shimmer is the only loading animation.

## Do's and Don'ts

### Do:
- **Do** start from a stock PatternFly 6 component and the OpenShift Console's conventions before writing any CSS.
- **Do** use `--pf-t--global--*` tokens or PF `Label` colors for new work; reach for `tokens.ts` constants only where PF has no equivalent.
- **Do** write every theme override for both `:root:not(.pf-v6-theme-dark)` and `.pf-v6-theme-dark`, and check both.
- **Do** pair every severity color with text or an icon (the `sr-only` cue pattern exists for this) so meaning survives without color.
- **Do** put the actionable item above the descriptive count on overview surfaces.
- **Do** keep motion inside `prefers-reduced-motion: no-preference`.

### Don't:
- **Don't** add new hard-coded hex values; migrate existing ones to PF tokens when touching them.
- **Don't** use severity reds, orange, or EPSS gold for anything that is not risk or workflow state.
- **Don't** spread the terminal palette or mono-everywhere styling outside the activity console.
- **Don't** add left-border accents to cards that are not urgency or stat cards.
- **Don't** replace PatternFly components with custom look-alikes, or override PF focus rings.
- **Don't** use `PageSectionVariants.light`, `isSmall`, or a `gold` label color; PatternFly 6 does not have them.
