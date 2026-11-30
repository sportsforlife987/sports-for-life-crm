---
name: SFL Master CRM
description: Electric Blue workspace for clear, compact CRM inspection.
colors:
  primary: "#1264ef"
  primary-hover: "#084fc8"
  canvas: "#f5f7fc"
  surface: "#ffffff"
  surface-alt: "#edf2f9"
  ink: "#142b43"
  muted: "#536782"
  line: "#dce4ef"
  selected: "#e9f1ff"
  connected: "#2459aa"
  violet: "#7147ce"
  cyan: "#007f9f"
  amber: "#9b650b"
  hover: "#f0f5ff"
  sidebar: "#0e1525"
  sidebar-ink: "#b2c0d6"
  sidebar-active: "#1d355c"
  wordmark: "#31b8ff"
  dark-canvas: "#0b1120"
  dark-surface: "#141e30"
  dark-surface-alt: "#1b2940"
  dark-ink: "#e8effb"
  dark-muted: "#a5b4cc"
  dark-line: "#2b3951"
  dark-primary: "#619cff"
  dark-selected: "#20385f"
  dark-focus: "#8cb6ff"
  dark-connected: "#9abbff"
  dark-chart-fill: "#1a3052"
  dark-button: "#3379eb"
  dark-button-hover: "#2267d6"
  dark-violet: "#bc9cff"
  dark-cyan: "#61d0ed"
  dark-amber: "#edbc63"
  dark-hover: "#1a2b46"
typography:
  headline:
    fontFamily: "'Segoe UI', Arial, sans-serif"
    fontSize: "32px"
    fontWeight: 650
    letterSpacing: "-.03em"
  metric:
    fontFamily: "'Segoe UI', Arial, sans-serif"
    fontSize: "34px"
    fontWeight: 650
    lineHeight: 1.15
    letterSpacing: "-.025em"
  body:
    fontFamily: "'Segoe UI', Arial, sans-serif"
    fontSize: "13px"
    lineHeight: 1.65
  table:
    fontFamily: "'Segoe UI', Arial, sans-serif"
    fontSize: "12px"
  label:
    fontSize: "12px"
    fontWeight: 600
    lineHeight: 1.5
rounded:
  button: "6px"
  tab: "7px"
  field: "8px"
  group: "9px"
  table: "10px"
  card: "12px"
spacing:
  compact: "8px"
  control: "12px"
  grid: "16px"
  card: "20px"
  section: "24px"
  workspace: "30px"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.surface}"
    rounded: "{rounded.button}"
    padding: "10px 16px"
  button-primary-hover:
    backgroundColor: "{colors.primary-hover}"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.button}"
    padding: "10px 16px"
  metric-card:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.card}"
    padding: "22px 20px"
  input:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.button}"
    padding: "8px"
  sheet-tab-active:
    backgroundColor: "{colors.selected}"
    textColor: "{colors.primary}"
    rounded: "{rounded.tab}"
    padding: "11px 18px"
  nav-active:
    backgroundColor: "{colors.sidebar-active}"
    textColor: "{colors.surface}"
    height: "46px"
---
# Design System: SFL Master CRM

## Overview

**Creative North Star: "SFL Electric Blue"**

A clear white workspace sits beside a deep navy navigation rail. Electric blue identifies actions, selections and brand details; compact typography and quiet borders keep dense CRM data legible. Dark mode carries the same hierarchy onto navy surfaces.

This records the implemented final Electric Blue theme layer in `web/style.css`. The existing S monogram and SFL wordmark are styled interface elements, not an official supplied logo asset. This visual redesign changes no business logic.

**Key Characteristics:**

- Crisp surfaces and a persistent navy anchor.
- Blue interaction states with violet, cyan and amber metric accents.
- Compact, keyboard-visible controls and tabular data.

## Colors

### Primary

Electric Blue marks primary actions, selected dates, links, focus and chart lines. Dark mode distinguishes the lighter accent from the stronger filled-button blue.

### Secondary

Violet, cyan and amber identify the second, third and fourth metric positions. Their matching dark tokens preserve distinction without introducing mint or teal branding.

### Neutral

Canvas, surface, alternate surface, ink, muted and line form the content hierarchy. The navy sidebar remains dark in both themes; its selected row is a blue-navy fill with white text and a brighter icon.

**The Blue Identity Rule.** Use the current blue theme tokens for branding and interactive states; do not reintroduce the superseded mint/teal surfaces or gradients.

## Typography

Segoe UI with Arial and sans-serif fallbacks is the shared interface family. Headings are compact and moderately heavy. Metrics and table numbers use tabular numerals.

The frontmatter defines desktop roles. Main headings become (25px) on mobile. Metric figures become (30px) at desktop widths up to (1380px), and (26px) at mobile widths. Metric labels are (11px) on mobile; helper text remains visually subordinate.

## Layout

Above (1100px), use a fixed labeled navigation rail (224px), matching header/main offsets and a sticky header (76px). The workspace has a maximum width (1920px) and desktop padding (36px 30px 28px).

At (1100px) and below, the rail rests at (76px); at (650px) and below, it rests at (60px). Compact navigation expands to a (220px) overlay through pointer hover, keyboard focus or its toggle without shifting content. Outside click and Escape close explicit expansion. Mobile header height is (70px).

Four equal metric columns become two at (1100px) and below. Desktop gaps are (16px); mobile gaps are (10px). Preserve horizontal table overflow, sticky headers and first column. Filter popovers remain attached to column actions rather than becoming a separate panel. Keep date controls above the overview and the live preview secondary.

## Elevation & Depth

Borders and tonal surface changes provide ordinary depth. Metric cards are flat, with short colored bars rather than gradients. Selected date presets have no shadow. Floating column filters use the sidecar's popover shadow; compact expanded navigation uses its overlay shadow. Desktop navigation has no expansion shadow.

## Shapes

Use gently rounded rectangles: small controls, grouped presets, table containers and cards use the normative frontmatter scale. Metric accent bars have rounded ends (2px). Keep the existing line icon language, with rounded caps and joins.

## Components

- **Buttons:** filled blue primary actions; bordered surface secondary actions. Hover follows the theme. Disabled controls have opacity (.5) and a not-allowed cursor.
- **Focus:** visible interactive targets use a (2px) theme-focus outline offset by (3px); global search uses an offset of (2px).
- **Search and fields:** surface/canvas fills, quiet borders and theme-aware text. Global search remains available through Ctrl/Cmd K.
- **Dates and tabs:** selected dates use solid blue; selected sheet tabs use a pale selected surface with blue text. Do not merge these distinct states.
- **Metrics:** white or dark-surface cards with blue, violet, cyan and amber bars; the numbers stay in the primary ink color.
- **Tables and filters:** compact rows, muted header cells, blue first-column emphasis, restrained row hover and (26px) column filter buttons. Keep loading, empty, error, coverage and partial-data states explicit.
- **Navigation:** labeled desktop links; compact overlay labels at smaller sizes. Retain the S monogram and SFL wordmark.
- **Theme:** default to system preference; persist an explicit choice only under localStorage key `sfl-theme`. Respect reduced motion: disable transitions and smooth scrolling. Rail expansion otherwise takes (160ms) with ease-out; brief control color transitions take (180ms) with ease.

## Do's and Don'ts

- **Do** use semantic theme variables so forms, charts and tables remain coherent in both themes.
- **Do** preserve keyboard focus, responsive overflow and reduced-motion support.
- **Do** preserve read-only CRM access, IST date behavior and existing data/filter semantics.
- **Don't** store credentials in browser storage or imply that visual changes enable CRM writes.
- **Don't** reintroduce mint/teal branding or gradient metric cards.
- **Don't** present the interface monogram as an official supplied logo.

