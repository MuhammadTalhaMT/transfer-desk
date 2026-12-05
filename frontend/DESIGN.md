---
name: Transfer Decision Agent control panel
description: A dressing room for recruitment decisions. The shortlist hangs as match shirts on a steel peg rail, and the pick's shirt is pulled forward and carries the answer.
colors:
  ground: "#F6F7F9"
  panel: "#FFFFFF"
  paper: "#FFFFFF"
  line: "#E5E7EB"
  line-2: "#EEF0F3"
  ink: "#0F172A"
  muted: "#475569"
  faint: "#64748B"
  navy: "#0B5D57"
  navy-2: "#0F172A"
  navy-3: "#14857B"
  kit: "#0F766E"
  cream: "#FFFFFF"
  cream-2: "#CCE7E3"
  club: "#64748B"
  rail: "#94A3B8"
  trim: "#B91C1C"
  trim-ink: "#FFFFFF"
  trim-soft: "#FDECEC"
  trim-dot: "#EF4444"
  ok: "#15803D"
  ok-soft: "#E8F5EC"
  warn: "#B45309"
  warn-soft: "#FDF3E4"
  ground-dark: "#0B1215"
  panel-dark: "#111B1F"
  paper-dark: "#16232A"
  line-dark: "#24343B"
  line-2-dark: "#1B292F"
  ink-dark: "#E6EDF0"
  muted-dark: "#A3B3BA"
  faint-dark: "#7D8F97"
  navy-dark: "#0A2724"
  navy-2-dark: "#071012"
  navy-3-dark: "#1F4D48"
  kit-dark: "#14857B"
  cream-dark: "#F0FDFA"
  cream-2-dark: "#3B6A65"
  club-dark: "#9FB0B7"
  rail-dark: "#4D6168"
  trim-dark: "#DC2626"
  trim-text-dark: "#F87171"
  trim-soft-dark: "#3A1517"
  ok-dark: "#4ADE80"
  ok-soft-dark: "#10291A"
  warn-dark: "#FBBF24"
  warn-soft-dark: "#33260C"
  brand: "#0F766E"
  brand-dark: "#2DD4BF"
  brand-soft: "#E6F4F2"
  brand-soft-dark: "rgba(45,212,191,.12)"
  brand-ink: "#0B5D57"
  brand-ink-dark: "#5EEAD4"
  surface: "#FFFFFF"
  surface-dark: "#111B1F"
  hover: "#F1F5F9"
  hover-dark: "#1A282E"
  chip: "#F1F5F9"
  chip-dark: "#1A282E"
  bad: "#B91C1C"
  bad-dark: "#F87171"
  bad-soft: "#FDECEC"
  bad-soft-dark: "#3A1517"
typography:
  figure:
    fontFamily: "Plus Jakarta Sans, system-ui, sans-serif"
    fontSize: "clamp(64px, 6.6vw, 92px)"
    fontWeight: 800
    lineHeight: 1
    letterSpacing: "-0.02em"
  figure-backtest:
    fontFamily: "Plus Jakarta Sans, system-ui, sans-serif"
    fontSize: "clamp(72px, 7vw, 104px)"
    fontWeight: 800
    lineHeight: 1
    letterSpacing: "-0.02em"
  kit-lettering:
    fontFamily: "Graduate, serif"
    fontSize: "20px"
    fontWeight: 400
    letterSpacing: "1.5px"
  figure-secondary:
    fontFamily: "Plus Jakarta Sans, system-ui, sans-serif"
    fontSize: "30px"
    fontWeight: 700
    lineHeight: 1
    letterSpacing: "-0.01em"
  headline:
    fontFamily: "Plus Jakarta Sans, system-ui, sans-serif"
    fontSize: "22px"
    fontWeight: 700
    letterSpacing: "-0.01em"
  title-name:
    fontFamily: "Plus Jakarta Sans, system-ui, sans-serif"
    fontSize: "23px"
    fontWeight: 700
    lineHeight: 1.3
    letterSpacing: "-0.01em"
  title:
    fontFamily: "Plus Jakarta Sans, system-ui, sans-serif"
    fontSize: "16px"
    fontWeight: 700
  body:
    fontFamily: "Plus Jakarta Sans, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: 1.45
  body-fact:
    fontFamily: "Plus Jakarta Sans, system-ui, sans-serif"
    fontSize: "17px"
    fontWeight: 600
  help:
    fontFamily: "Plus Jakarta Sans, system-ui, sans-serif"
    fontSize: "14.5px"
    fontWeight: 400
    lineHeight: 1.5
  label:
    fontFamily: "Plus Jakarta Sans, system-ui, sans-serif"
    fontSize: "13px"
    fontWeight: 500
  caption:
    fontFamily: "Plus Jakarta Sans, system-ui, sans-serif"
    fontSize: "12.5px"
    fontWeight: 500
  clock:
    fontFamily: "Plus Jakarta Sans, system-ui, sans-serif"
    fontSize: "12px"
    fontWeight: 700
    letterSpacing: "0.1em"
  formula:
    fontFamily: "ui-monospace, SF Mono, Menlo, monospace"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.6
rounded:
  focus: "4px"
  sm: "6px"
  control: "7px"
  md: "8px"
  button: "12px"
  field: "10px"
  panel: "12px"
  pill: "99px"
  chip: "14px"
spacing:
  2xs: "6px"
  xs: "10px"
  sm: "14px"
  md: "18px"
  lg: "22px"
  xl: "28px"
  gutter: "40px"
  gutter-mobile: "16px"
  container: "1360px"
components:
  button-primary:
    backgroundColor: "{colors.brand}"
    textColor: "{colors.cream}"
    rounded: "{rounded.button}"
    padding: "0 22px"
    height: "48px"
  button-primary-dark:
    backgroundColor: "{colors.brand-dark}"
    textColor: "#042F2E"
    rounded: "{rounded.button}"
  button-ghost:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.button}"
    padding: "0 22px"
    height: "48px"
  button-ghost-hover:
    backgroundColor: "{colors.hover}"
  button-danger:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.bad}"
    rounded: "{rounded.button}"
    padding: "0 22px"
    height: "48px"
  button-danger-hover:
    backgroundColor: "{colors.bad-soft}"
  button-danger-dark:
    textColor: "{colors.bad-dark}"
  menu-button:
    backgroundColor: "transparent"
    textColor: "{colors.ink}"
    rounded: "10px"
    padding: "6px 8px 6px 12px"
    height: "48px"
  menu-card:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.panel}"
    padding: "12px"
    width: "280px"
  menu-item:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.field}"
    height: "40px"
  sidebar:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    width: "248px"
  sidebar-link:
    backgroundColor: "transparent"
    textColor: "{colors.muted}"
    rounded: "10px"
    padding: "0 12px"
    height: "44px"
  sidebar-link-current:
    backgroundColor: "#F3FAF9"
    textColor: "{colors.brand-ink}"
    rounded: "0 10px 10px 0"
    height: "44px"
  menu-seg:
    backgroundColor: "{colors.chip}"
    textColor: "{colors.muted}"
    rounded: "{rounded.field}"
    padding: "3px"
  menu-seg-thumb:
    backgroundColor: "{colors.brand}"
    textColor: "{colors.cream}"
    rounded: "{rounded.md}"
    height: "28px"
  mini-seg:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.muted}"
    rounded: "{rounded.md}"
    padding: "2px"
  mini-seg-thumb:
    backgroundColor: "{colors.kit}"
    textColor: "{colors.cream}"
    rounded: "{rounded.sm}"
    height: "28px"
  mini-seg-thumb-dark:
    backgroundColor: "{colors.cream}"
    textColor: "{colors.navy-2-dark}"
  input-question:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.ink}"
    rounded: "{rounded.field}"
    padding: "14px 16px"
    height: "52px"
  chip:
    backgroundColor: "{colors.chip}"
    textColor: "{colors.muted}"
    rounded: "99px"
    padding: "5px 10px"
  help-leaf:
    backgroundColor: "{colors.ink}"
    textColor: "#F8FAFC"
    typography: "{typography.help}"
    rounded: "{rounded.panel}"
    padding: "14px 16px"
    width: "320px"
  help-leaf-tabbed:
    backgroundColor: "{colors.ink}"
    textColor: "#F8FAFC"
    typography: "{typography.help}"
    rounded: "{rounded.panel}"
    padding: "14px 16px"
    width: "360px"
  clock-strip:
    backgroundColor: "{colors.bad-soft}"
    textColor: "{colors.bad}"
    typography: "{typography.clock}"
    height: "24px"
  badge:
    backgroundColor: "{colors.warn}"
    textColor: "#FFFFFF"
    rounded: "99px"
    height: "20px"
  pill-ok:
    backgroundColor: "{colors.ok-soft}"
    textColor: "{colors.ok}"
    rounded: "{rounded.pill}"
    height: "26px"
  pill-warn:
    backgroundColor: "{colors.warn-soft}"
    textColor: "{colors.warn}"
    rounded: "{rounded.pill}"
    height: "26px"
  pill-idle:
    backgroundColor: "{colors.chip}"
    textColor: "{colors.muted}"
    rounded: "{rounded.pill}"
    height: "26px"
  panel:
    backgroundColor: "{colors.surface}"
    rounded: "14px"
  hanger-pick:
    backgroundColor: "{colors.panel}"
    rounded: "{rounded.panel}"
    padding: "14px 22px 0"
  shirt:
    backgroundColor: "{colors.kit}"
    textColor: "{colors.cream}"
    width: "100px"
  shirt-pick:
    backgroundColor: "{colors.kit}"
    textColor: "{colors.cream}"
    width: "150px"
  shirt-dark:
    backgroundColor: "{colors.kit-dark}"
    textColor: "{colors.cream}"
  date-picker:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "14px"
    padding: "14px"
    width: "300px"
  date-day-selected:
    backgroundColor: "{colors.kit}"
    textColor: "{colors.cream}"
    rounded: "{rounded.md}"
    height: "36px"
  budget-track:
    backgroundColor: "{colors.line-2}"
    height: "10px"
  budget-used:
    backgroundColor: "{colors.kit}"
    height: "10px"
  budget-used-dark:
    backgroundColor: "{colors.cream}"
  meter:
    backgroundColor: "{colors.line-2}"
    height: "8px"
  bar-agent:
    backgroundColor: "{colors.kit}"
    height: "14px"
  bar-club:
    backgroundColor: "{colors.club}"
    height: "14px"
  bar-other:
    backgroundColor: "{colors.rail}"
    height: "14px"
  toast:
    backgroundColor: "{colors.ink}"
    textColor: "#F8FAFC"
    rounded: "{rounded.panel}"
    padding: "12px 18px"
---

# Design System: Transfer Decision Agent control panel

## Overview

**Creative North Star: "The Dressing Room"**

The shortlist is a row of match shirts hung on dressing-room pegs along a steel rail. The pick's shirt is pulled forward into a paper panel and carries the answer: one big kit-lettered figure (the chance to beat the pool) and three facts, each with a "?" that opens a help leaf with its source and two readings, Simple and Expert, on tabs. Everything else in the room is quiet: a warm locker-room ground, flat paper panels with hairline borders, one navy kit, cream lettering, and a single red trim that only ever means "the clock is simulated" or "look at this".

Density is moderate and readable for a sporting director first. The page always shows the question as understood, the five shirts, the verdict line, the "why" band (pitch slot, league move, club rules) and the backtest record line. "Show the working" opens the formal problem, the price/value scatter, the sensitivity grid and the sources on Ask; on Backtest its own "Show the working" opens calibration, the weight sweep and the verdicts. There is no page-wide detail switch: every "?" carries both readings. Nothing snaps: every state change is eased with GSAP, and the signature move is the shirts re-hanging (a Flip reorder, then an elastic swing on their pegs). Dark mode is the same room with the lights down: navy-black ground, the kit stays navy with cream trim.

**Teal shell (port of the design mockup).** The shell now wears the mockup's teal: a cool white ground, white cards with a soft card shadow (`--card-shadow`, 14px radius `--r`), one teal brand (`--brand`, `--brand-ink`) and Plus Jakarta Sans throughout. The token names of the navy world are kept so every page rule keeps working (`--navy`, `--kit`, `--cream` now hold teal, ink and white values); new names (`--brand`, `--surface`, `--hover`, `--chip`, `--good`, `--bad`, `--pop-*`, `--toast-*`) carry the mockup's roles. Dark mode is the same room in teal-black, with teal-300 marks. Where a section below still says navy or cream, read the token, not the word: the values in Colors are current.

This world replaces the retired sticker-album world. It refuses the category defaults of a KPI dashboard, a chat transcript, or a data table as the hero.

**Key Characteristics:**
- Shirts on a peg rail are the shortlist; rank is the shirt number; the pick is the only shirt in a panel.
- Plus Jakarta Sans everywhere, the one big figure in 800; Graduate survives only in the shirt print (SVG text).
- Red trim is rationed to the simulated clock and alerts.
- Every technical term carries a "?" help leaf with a source line, a Simple tab for the sporting director and an Expert tab for the analyst.
- The working (formal problem, scatter, grids) sits behind its own "Show the working" button; "Why these numbers" always shows.
- GSAP-eased motion everywhere; reduced motion collapses every duration to 0.

## Colors

A cool white room, one teal kit, white lettering, and a rationed red. The token names below are the navy world's; the values are the teal mockup's (all three blocks in `app.css`, the dark media block and `[data-theme="dark"]` identical). Tokens that change with the theme have a `-dark` sibling in the frontmatter (only `trim-ink` does not change; `cream` and `cream-2` now do); the draft defines them under `:root`, `@media (prefers-color-scheme: dark)` (unless `data-theme="light"`) and `:root[data-theme="dark"]`. Port all three blocks; the Theme group in the header menu (Light / Dark) sets `data-theme` on `<html>`.

| CSS variable | Light | Dark | Role |
|---|---|---|---|
| `--ground` | #F6F7F9 | #0B1215 | page ground, hover and selected rows, trace track |
| `--panel` | #FFFFFF | #111B1F | panels, pick hanger, inputs, chips |
| `--paper` | #FFFFFF | #16232A | floating layers, sensitivity cells, confirm textarea |
| `--line` | #E5E7EB | #24343B | borders, dividers, off dots |
| `--line-2` | #EEF0F3 | #1B292F | tracks, row rules, idle pill |
| `--ink` | #0F172A | #E6EDF0 | text, runner-up, budget cap, help leaf and toast fill (through `--pop-bg` and `--toast-bg`) |
| `--muted` | #475569 | #A3B3BA | secondary text |
| `--faint` | #64748B | #7D8F97 | idle "?" glyph, diagonals |
| `--navy` | #0B5D57 | #0A2724 | no rule since the sidebar replaced the navy header; kept as a palette entry |
| `--navy-2` | #0F172A | #071012 | segmented well, peg heads |
| `--navy-3` | #14857B | #1F4D48 | no rule since the sidebar replaced the navy header; kept as a palette entry |
| `--kit` | #0F766E | #14857B | shirts and navy fills carrying cream text; light-mode data marks |
| `--kit-trim` | #FFFFFF | #F0FDFA | shirt lettering, collar and cuffs |
| `--cream` | #FFFFFF | #F0FDFA | text on navy fills, thumbs; dark-mode data marks |
| `--cream-2` | #CCE7E3 | #3B6A65 | the wordmark's second arrow, small text on navy cells, 3D pitch zone labels |
| `--club` | #64748B | #9FB0B7 | "Clubs' real signings" series |
| `--rail` | #94A3B8 | #4D6168 | peg rail, baselines, benched shirts |
| `--trim` | #B91C1C | #DC2626 | clock strip and badge fill |
| `--trim-text` | #B91C1C | #F87171 | red text and strokes (danger button, bench tag, data-end ring) |
| `--trim-ink` | #FFFFFF | #FFFFFF | text on the clock strip |
| `--trim-dot` | #EF4444 | #F87171 | the red dot on the sidebar's clock menu button |
| `--trim-soft` | #FDECEC | #3A1517 | red wash (danger hover, Rejected pill, failed check) |
| `--ok` / `--ok-soft` | #15803D / #E8F5EC | #4ADE80 / #10291A | passed, Approved |
| `--warn` / `--warn-soft` | #B45309 / #FDF3E4 | #FBBF24 / #33260C | Waiting, Sweep next, note icon |
| `--btn` / `--btn-ink` | #0F766E / #FFFFFF | #2DD4BF / #042F2E | primary button fill and text |
| `--focus` | #0F766E | #5EEAD4 | focus outline |
| `--hatch` | rgba(15,118,110,.10) | rgba(94,234,212,.08) | practice-year shading, not-run sweep cells |
| `--shadow` | see Elevation | see Elevation | floating layers |
| `--sb-bg` | #FFFFFF | #111B1F | sidebar ground (`panel`) |
| `--sb-ink` / `--sb-muted` | #0F172A / #475569 | #E6EDF0 / #A3B3BA | sidebar text: current and hovered links, card values / idle links, group headings, fact labels |
| `--sb-line` | #E5E7EB | #24343B | sidebar edge, card and menu button borders, rail dividers |
| `--sb-hover` | #F1F5F9 | #1A282E | link and button hover fill |
| `--sb-accent` / `--sb-accent-soft` | #0F766E / #F3FAF9 | #2DD4BF / rgba(45,212,191,.10) | the current page's 4px bar and text / its tint; "Desk" in the wordmark |
| `--sb-tip-bg` / `--sb-tip-ink` | #0F172A / #F8FAFC | #E6EDF0 / #0B1215 | the rail's tooltips |

### Primary
- **Kit Navy** (`navy` / `kit`): the wordmark's square, shirt fabric, primary buttons, the pick's data marks in light mode (price meter, range tick, budget used, dot array "on", agent bar, pick dot, calibration line, LLM bars in the run trace), the selected date and the mini-seg thumb. In dark, `navy` deepens (`navy-dark`) and `kit` lifts to `kit-dark`, which stays on navy fills that carry cream text (shirts, the pitch token and zone, the selected date, the pick cell in the sensitivity grid).
- **Dressing Room Navy Deep** (`navy-2`): segmented control well, peg heads, empty-state pegs, text on cream thumbs.
- **Line Navy** (`navy-3`): kept in the palette; no rule uses it since the header became the sidebar.

### Secondary
- **Kit Cream** (`cream`): shirt names, numbers, collar and cuff trim; the wordmark's first arrow; text on navy buttons; in dark, the sidebar's accent (current page bar and text, "Desk"). In dark mode cream also becomes the data colour: meters, budget used, dots, agent bar, pick dot, calibration line, LLM trace bars, big figures, the mini-seg thumb and the primary button fill all flip to cream, because thin navy marks vanish on a navy-black ground.
- **Cream Muted** (`cream-2`): the wordmark's second arrow; small text on navy cells.

### Tertiary
- **Red Trim** (`trim`, dark fill `trim-dark`, dark text and strokes `trim-text-dark`, wash `trim-soft`): the SIMULATED CLOCK strip and alerts only. Text on the strip is `trim-ink`.
- **Club Warm Neutral** (`club`, dark `club-dark`): the comparison series "Clubs' real signings" in backtest bars and the summer-by-summer strip.

### Neutral
- **Locker Ground** (`ground`): page background; also hover/selected row fill and run-trace track.
- **Panel Paper** (`panel`): panels, the pick hanger, inputs, chips, mini-seg well.
- **White Leaf** (`paper`): floating layers (tooltip, date picker; the help leaf and the citation pop are now dark ink cards on `--pop-bg` with `--pop-ink` text, `--pop-muted` source lines and `--pop-line` borders, in both themes), sensitivity cells, the confirm textarea.
- **Hairline** (`line`): panel borders, section dividers, chip borders, other-player tokens on the pitch, off dots.
- **Soft Hairline** (`line-2`): meter and bar tracks, table row rules, idle pill.
- **Steel Rail** (`rail`): the peg rail and hooks, field hover border, baseline bars, scatter points, benched shirts, dashed close-call chip.
- **Ink** (`ink`): text, runner-up marks, the budget cap line. The toast uses `--toast-bg` / `--toast-ink` (ink on light, light on dark). **Muted** (`muted`) for secondary text and captions; **Faint** (`faint`) for idle "?" glyphs and diagonals.
- **Status**: `ok` / `ok-soft` for passed rules and Approved; `warn` / `warn-soft` for Waiting, "Sweep next" and the honest-read note icon.

### Named Rules
**The Red Trim Rule.** Red (`trim`, `bad`, `bad-soft`, `trim-text`, `trim-dot`) appears only on the SIMULATED CLOCK strip (a `bad-soft` wash with `bad` text, as in the mockup) and on alerts: the red dot on the sidebar's clock menu button (shown exactly when the strip is), the Approvals count (now `warn` amber, so the count reads as waiting work, not an error), the "Needs a non-EU place" bench tag, the destructive Reject and Confirm rejection buttons, the Rejected pill, a failed-rule check, and the data-end ring in the date picker. It is never a chart series, a brand accent or a decoration.

**The Club Series Rule.** Comparison series are never red. "Clubs' real signings" uses `club` (warm neutral); the runner-up uses `ink` (an outlined mark); baselines use `rail`. Only the agent or pick series uses `kit` (cream in dark).

**The Navy Kit Rule.** Shirts stay navy in both themes (`kit`, `kit-dark` in dark) with cream collar, cuff trim and lettering. Benched shirts drop to `rail`. Navy stays wherever it is a fill carrying cream text (shirts, pitch token, selected date, sensitivity pick cell); thin data marks and bare figures flip to cream in dark.

## Typography

**Display Font:** Plus Jakarta Sans 800 for the one big figure (`.kit`); Graduate (with serif fallback) only for the shirt print (`svg .kit`, `.gr-num`, the 3D pitch shirt)
**Body Font:** Plus Jakarta Sans 400 to 800 (with system-ui, sans-serif), loaded from Google Fonts in `base.html` with Graduate
**Label/Mono Font:** ui-monospace, SF Mono, Menlo for the formal problem only

**Character:** Graduate is the collegiate block lettering printed on a shirt; it is the kit, not the interface. Plus Jakarta Sans is the mockup's geometric grotesk: plain labels, firm 800 headings and figures.

### Hierarchy
- **Figure** (Plus Jakarta Sans 800, -0.02em, tabular figures, clamp(64px, 6.6vw, 92px), line-height 1): the pick's chance to beat the pool. Backtest uses **Figure Backtest** (clamp(72px, 7vw, 104px)). The player profile uses the same step for his latest market value (static, no count-up). Colour `kit`, cream in dark. Counts up on entry.
- **Kit lettering** (Graduate 400, 17px for names over 7 characters, else 20px, 1.5px tracking, set on an arc; the number at 96px): inside the shirt SVG (200 by 216 viewBox), uppercase surname, rank as the number.
- **Figure Secondary** (700, 24 to 30px, line-height 1, -0.01em): non-pick shirt figures (24px) and the league-move percentage (30px). Schibsted, never Graduate.
- **Headline** (700, 22px, -0.01em): page titles such as "1 waiting for you".
- **Title Name** (700, 23px, 1.3): the pick's player name. Other hangers use 15px 700.
- **Title** (700, 16px): section and card titles, always followed by a "?" where the term needs one.
- **Body** (400, 15px, 1.45): base text. Why-band paragraphs run 14px muted at max 42ch.
- **Body Fact** (600, 17px): the pick's three fact values; 16px on smaller hangers, 14px on mobile cards.
- **Help** (400, 14.5px, 1.5): help leaf body; heading 13px 700; source 12px muted.
- **Label** (500, 13px) and **Caption** (500, 12.5px): chips, fact labels, meta, legends, table headers (600).
- **Clock** (700, 12px, 0.1em tracking): "SIMULATED CLOCK: yyyy-mm-dd" written in capitals in the copy; the short line after it is 12px 400.
- **Formula** (mono 13px, 1.6): the formal problem block only.

### Named Rules
**The One Big Figure Rule.** One big figure per screen (the pick's chance on Ask, the headline rate on Track record, the latest market value on a player profile), set in the `.kit` class: Plus Jakarta Sans 800. Graduate is only the shirt print (names and numbers inside the shirt SVG). Every other number is Plus Jakarta Sans at its own weight.

**The Tabular Rule.** The big figure (`.kit`) sets `font-variant-numeric: tabular-nums`, so its count-up does not change width; a few right-aligned value columns do too (`.st-v` in `settle.css`). Elsewhere align numbers with grid columns or `text-align: right`.

## Layout

- **Container:** max 1360px, centred, 40px side padding (16px at 760px and below). Main has 28px top and 72px bottom padding.
- **Sidebar** (`header.sb#sidebar`, styles in `sidebar.css`): a sticky full-height column, 248px wide, `--sb-bg` ground with a 1px `--sb-line` right edge, 18px by 12px padding; the main column (strip, busy note, flash, page, footer) takes the rest of the width. Colours come only from the `--sb-*` tokens and the shared ones.
  - Top: the wordmark (`.sb-logo`, a link to Ask named "Transfer Desk, Ask"): a 30px `kit` square, 8px radius, with two arrows passing each other (cream and `cream-2`, 2.4px strokes), then "Transfer" in 700 and "Desk" in 800 `--sb-accent`, 18px, -0.02em tracking. The wordmark belongs to the sidebar only; page titles and the README keep "Transfer Decision Agent". Beside it the collapse button (`#sbCol`, 32px, a panel icon whose chevron points the way it will move, `aria-expanded`, `aria-controls="sidebar"`, "Collapse sidebar" or "Expand sidebar", title naming the `[` key).
  - Pages (`nav.sb-nav`, "Pages") in two groups, each a `role="group"` named by its heading (11.5px 700 uppercase, 0.07em tracking, `--sb-muted`): Decide (Ask, Approvals with its count badge) and Review (Track record, Replay, Activity; Activity is current on a single run too). The labels are the mockup's; the URLs stay `/`, `/queue`, `/backtest`, `/replay`, `/runs` (frontend/PRODUCT.md, Naming). A link (`.sb-link`, position relative) is 44px, 0 12px, 10px radius, a 20px stroke icon and 15px 600 `--sb-muted`; hover `--sb-hover`. The current page (`aria-current="page"`) gets a 4px `--sb-accent` bar at its left edge (6px from top and bottom) with the link's left corners squared (radius 0 10px 10px 0), a `--sb-accent-soft` tint, 700 `--brand-ink` text and a `--sb-accent` icon.
  - On a short window (expanded, above 900px) the pages scroll inside the sidebar (`.sb-nav` takes the free height, `overflow-y: auto`), so the card and the clock menu button stay in view down to a 500px tall window. The rail does not scroll: its tooltips sit outside it and fit at that height.
  - Foot: the club card, then the clock menu button. The card (`#sbClub`, a `--r` radius `--surface` card with a 1px `--sb-line` border, the card shadow, 12px padding) shows the club's crest in a 36px tile (10px radius). When `club_card.crest` is set (`{url, credit}`, from API-Football's club logo for the stored club) the tile holds the image on white in both themes (`.crest[data-img]`, 78% of the tile, `object-fit: contain`, `referrerpolicy="no-referrer"`, lazy) with the credit ("Crest: API-Football") as its title; the initials sit under it and show if the image fails to load (its `onerror` drops the image and the `data-img` flag). With no crest it shows the initials only (two letters: the first letters of its first two words, skipping club-form words such as FC or CF, or the first two letters of a one-word name), the club name (14.5px 700) and league (12.5px `--sb-muted`), then three facts read from the club profile as stored, nothing invented: "Non-EU places" (N free, or "no limit"), "Squad places" (N free, "rule off", or "needs a club from the list" for a typed club), "Default budget" (EUR xM, like the rest of the app, or "not set"); each fact's title names the preference it comes from. Then "Edit" (primary) and "Switch club" (36px). With no profile it reads "No club set" with a dashed tile and one "Set your club" button. The data is `club_card` in every page's base context (one SQLite read, `context.club_card`).
  - The clock menu button (`#menuBtn`, see Buttons) sits under the card. The menu (`#hmenu`, `role="menu"`, "Clock and view") is a 280px `paper` card (12px radius, 1px `line`, floating shadow, 12px padding, 10px gaps) that opens to the right of the sidebar, 12px clear of its edge, its bottom level with the button's: the date button and "+30 d" on one row (38px `panel` items, 8px radius), then "Use latest data" (only while the clock is set; it posts today's date straight through the form, which clears the clock, so asks are decided as of the data end; the date label is not rewritten while the request runs; inside the date picker the same words only select the data end, see Date picker), then "Theme: Light / Dark", a `ground` well with a `kit` thumb and cream text (cream thumb, deep navy text in dark).
  - **Rail** (collapsed, `html[data-sb="collapsed"]`, 76px): the wordmark keeps only its square, with the collapse button under it; links show only their icons, centred; the group headings become 1px `--sb-line` dividers (the first is dropped); the Queue count sits on the icon's top right with a 2px `--sb-bg` ring; the card becomes its 36px initials tile (a link that opens the drawer) and the menu button its calendar icon with the red dot. Hovering or focusing any of these shows its name in a tooltip 12px to the right (`--sb-tip-bg`, `--sb-tip-ink`, 13px 600, 8px radius). The tooltips are `aria-hidden` copies; each control keeps its own accessible name (labels are visually hidden, not removed). The state is saved in `localStorage` (`tda-sidebar`, "collapsed" or "expanded") and applied in the pre-paint script, so a reload never flashes. With nothing saved, a window narrower than 1200px starts as the rail, so the main column keeps more of its width. The `[` key toggles it, except while typing in a field, with Ctrl or Cmd, or with the drawer, the date picker, the menu or a help leaf open.
  - **Club drawer** (`#clubDrawer`, a modal dialog named "Club profile"): Edit, Switch club and the rail's tile open a 480px `panel` drawer from the right over a scrim (ink at 38%), with the page scroll locked. Its body is loaded each time from `GET /club/panel`: the same club profile form as the `/club` page, which is where Edit and Switch club go without JavaScript (`partials/club_profile.html`, ids prefixed `dr-`), posting to `/preferences` into the drawer. A save shows "Saved." (a forget, "Removed.") in an `ok-soft` line, repeated in a visually hidden status region that stays while the body is swapped, and redraws the sidebar card out of band. A refused save keeps the drawer open with the reason under the field and focuses that field, or the reason itself when it names no single field. A load or save that fails (a 500, no answer, a timeout) shows its reason in a `trim-soft` alert line under the drawer's header, never in the page's flash under the scrim. While the drawer is open the page behind is `inert` and the help leaf moves inside the dialog, so a "?" in the form opens a leaf within it; scrolling the drawer's body closes an open leaf. A form's buttons are disabled while it posts. The openers are links with `role="button"`, `aria-haspopup="dialog"` and `aria-expanded`, and Space opens them as Enter does. Focus starts on the drawer title (Switch club: on the club picker), Tab cycles inside the drawer, Esc closes an open help leaf first and then the drawer, and focus goes back to the button that opened it. The close button is 40px with a centred 14px cross. Without JavaScript, Edit and Switch club are links to Queue's form.
  - **Strip:** the SIMULATED CLOCK strip sits at the top of the main column: a `bad-soft` ground, `bad` text and a hairline under it in `bad` at 22%, min 24px, centred, 12px text, "SIMULATED CLOCK: yyyy-mm-dd" in 700 with 0.1em tracking plus one short line ("Outcomes after this date stay hidden."; unset clock: "The clock is not set and the data ends here."). It shows whenever the date asks are decided as of is not today. A cite button ends the line (cream mark on red, a 20px mark with a 44px hit area): its pop says where the date comes from (the replay clock, or the data end of the pinned snapshot) and names the data version, so the source is reachable by keyboard and touch, not only by hover.
- **Ask:** question row (field plus 52px Solve, 10px gap), "Understood as" chips (6px gap). Then the peg rail: a grid of `minmax(460px, 2.7fr)` for the pick plus four `minmax(0, 1fr)` columns, 10px column gap. Each hanger spans six subgrid rows (peg and shirt, name, figure, price, value, plays) so facts align across all five shirts. The rail bar runs 14px past both edges. Below: actions row (primary, ghost, then the verdict line taking the rest), then the why band (three columns at 1.15fr / 1fr / 1.1fr divided by hairlines), then the record line and "Show the working". The working is a two-column grid with 18px gaps.
- **Queue:** proposal panel as a three-column grid (mini rail, text, actions), 28px gaps, 24px by 26px padding; confirm panel spans the full width below.
- **Backtest:** hero figure panel and bars panel at `minmax(280px, .9fr)` / 1.6fr with 22px gap; full-width summer strip and "Why these numbers" panels below.
- **Runs:** full-width table panel, then the run trace (Gantt of 150px name, track, 70px duration).
- **Breakpoint 1100px:** why band becomes two columns with the third spanning, the working and Backtest grids go to one column.
- **The Ask rail answers to the result's own width** (a container query on `.result`, not the window, since the sidebar takes 248px or 76px of it). Five columns need the pick's 460px plus about 138px for each of the other four, measured on the demo runs, so below a result width of 1056px the rail becomes the swipeable row described under 760px: 168px hanger cards, shirts 96px and the pick shirt 160px, the pick at `min(100cqw - 16px, 560px)`, and at the full `100cqw - 16px` in a phone-sized result of 728px or less (one shirt alone takes the full width), the rail bar hidden, the "Swipe for 2 to 5" hint shown, and the close-call chip allowed to wrap. With the sidebar expanded that is below a 1384px window; as the rail, below 1212px.
- **Breakpoint 900px (sidebar):** no rail and no collapse button. The sidebar becomes a top bar: the wordmark, the club's initials tile (44px, opens the drawer) and the clock menu button (44px, its chevron pointing down) on a 56px row, then the pages as one row (44px links, each growing to fill, scrolling sideways if they overflow; the group headings hide and the current page's bar lies along the bottom edge), then the strip, which wraps to two lines on a phone. The menu becomes a full-width sheet under the first row (square top, 12px bottom radius) with 44px items and 44px segment buttons. The sheet covers the strip, so while the strip shows the sheet opens with the same label as a one-line red heading ("SIMULATED CLOCK: yyyy-mm-dd", 12px 700, 0.1em tracking, `trim` ground, min 24px); it is `aria-hidden` because the strip and the button already say it. Link focus rings sit inside the links (`outline-offset: -2px`) so the scrolling row never clips them. The drawer fills the width. At 440px and below the wordmark drops to 16px and the button shows a two-digit year ("12 Jun 22"); the strip right under it carries the full date.
- **Breakpoint 760px:** 16px side padding; question row stacks with a full-width Solve (the rail is already the swipeable row, by its own width: `scroll-snap-type: x mandatory`). Why band, proposal and bar rows go single column; action buttons flex to fill; tables reflow into two-column grid rows.
- **Rhythm:** 6 / 10 / 14 / 18 / 22 / 28px steps; panels pad 20 to 26px.

## Shell seams (page sheets, page scripts, aside)

- **Stylesheets.** `app.css` holds the tokens and everything shared (shell, buttons, pills, panels, popovers, toast, picker, the shirt); `sidebar.css` the sidebar, drawer and the aside grid. Each page links its own sheet through `{% block page_css %}` in `base.html`, placed right after `app.css` so the cascade order is the one the single sheet had: `ask.css` (ask.html and the result, progress, steps, explain, reveal and follow-up partials), `queue.css` (Approvals), `runs.css` (Activity and a single run), `backtest.css` (Track record). A rule lives in a page sheet only when every selector names a class used by that page alone; shared names stay in `app.css`. Colours come from tokens only.
- **Scripts.** `js/shell.js` (every page) runs the shell: sidebar, menu, date picker, theme, flash, help leaves, citations, HTMX wiring. Each page adds its script through `{% block page_js %}` (`js/ask.js`, `js/queue.js`, `js/runs.js`, `js/backtest.js`, loaded `defer`). A page script registers hooks with `window.TDA.on(point, fn)`; the shell calls them in order and stops at the first handler that returns `true`. Points: `boot`, `click:chart`, `click`, `click:late`, `escape`, `keydown:early`, `keydown`, `input`, `resize`, `beforeSwap`, `load`, `afterSettle`, `historyRestore:early`, `historyRestore`, `fail`. `window.TDA` also exports the shared helpers (`RM`, `T`, `$`, `$$`, `G`, `F`, `to`, `fromTo`, `set`, `store`, `easeText`, `placeThumb`, `countFig`, `setWork`, `syncWork`, `keepWork`, `closePop`, `flash`, `hideFlash`). The shell boots on `DOMContentLoaded`, after every deferred page script has registered.
- **Aside.** A page that fills `{% block aside %}` gets `.shell.has-aside`: from 1280px up the shell is three columns (`--sb-w` 248px, the main column, `--aside-w` 360px) and the aside (`#aside`, "Follow-up") is a sticky full-height column with a `--line` left edge and its own scroll. Below 1280px, and on any page that leaves the block empty, `.aside` is not shown and the layout is the two-column one. Ask fills it with `partials/followup_column.html` (`fu_slot = "aside"`), which renders nothing yet: the follow-up box stays under the answer (`fu_slot = "result"` in `partials/result.html`) until the chat column moves it, so the HTMX fragment keeps `#followup`.
- **Agent entry.** `partials/agent_entry.html`, included once in the pick's hanger, is an empty slot for the agent's entry point.

## Elevation & Depth

The room is flat. Panels sit on the ground with a 1px `line` border and no shadow; sections are divided by hairlines, not cards. Depth is reserved for things that float above the room and for the pick's shirt.

### Shadow Vocabulary
- **Floating layer** (`box-shadow: 0 10px 24px rgba(14,29,69,.14), 0 2px 6px rgba(14,29,69,.08)`; dark `0 12px 28px rgba(0,0,0,.45), 0 2px 6px rgba(0,0,0,.3)`): help leaf, chart tooltip, date picker, toast.
- **Pick shirt** (`filter: drop-shadow(0 10px 12px rgba(14,29,69,.22))`): the pick's shirt only, so it reads as pulled forward off the rail.
- **Primary hover** (`box-shadow: 0 6px 16px rgba(14,29,69,.25)`): primary button hover.
- **Bench tag** (`box-shadow: 0 4px 10px rgba(0,0,0,.08)`): the tilted "Needs a non-EU place" tag.

### Named Rules
**The Flat Room Rule.** Panels never carry shadows. A shadow means the thing is floating (popover, picker, toast) or is the pick's shirt.

## Shapes

Soft, practical corners: 14px (`--r`) for panels, cards and the date picker; 12px for the pick hanger, buttons, help leaf and toast; 10px for fields, menu items and sidebar links; 8px for segmented wells, sensitivity cells, date cells and the formula block; 6px for thumbs; 14px for the dashed example chips; full rounds (99px) for pills and the "Understood as" chips. Peg heads, dots, tokens and "?" glyphs are circles. The shirt is a fixed SVG silhouette (`#shirt` symbol: V collar arc, set-in sleeves with cuff stroke) and is the only figurative shape; the brand mark is the same silhouette in cream. Dashed borders carry meaning: an editable chip, the close-call chip, a runner-up cell in the sensitivity grid, the over-budget ghost on the budget bar, and the not-run sweep cells (hatched with `--hatch`).

## Components

### Buttons
- **Shape:** 12px radius, 48px tall (52px in the question row), 0 22px padding, 15px 700, icon 17px with a 9px gap.
- **Primary:** navy fill with cream text; in dark, cream fill with deep navy text. Hover adds the primary hover shadow; active moves down 1px. Busy state hides the label and shows a 18px ring spinner.
- **Ghost:** transparent with a 1px `ink` border; hover fills `panel`.
- **Danger (Reject, Confirm rejection):** transparent, 1px border and text in red trim (`trim-text-dark` in dark); hover fills `trim-soft`.
- **Quiet (Cancel):** 40px, muted text, hover ink.
- **Clock menu button** (`#menuBtn`, foot of the sidebar, the mockup's decision-date button): full width, min 48px, 10px radius, no border, transparent, hover and open `--sb-hover`: an 18px calendar icon carrying the red dot (`trim-dot`, 8px, ringed in `--sb-bg`) whenever the strip shows, then two lines, "Decision date" (`.mb-k`, 11.5px 600 `--ink-3`, hidden at 440px and below) over the date (`.mb-date`, 13.5px 700 `--sb-ink`, "12 Jun 2022"), and a chevron pointing toward the menu that turns half a turn while it is open. `aria-haspopup="menu"`, `aria-expanded`, `aria-controls="hmenu"`.
- **Menu items:** 38px (44px at 900px and below), 8px radius, 1px `line` border, `panel` fill, ink 14px 600, hover `ground`; disabled at 45% opacity with a title explaining why (for example "The data ends on 12 Jun 2026, so there is nothing after it to replay.").
- **Focus:** 2px outline in `navy` (cream in dark), 2px offset, 4px radius, on every interactive element.

### Segmented controls (Theme, help leaf tabs) and the page links
- **Page links:** see Layout, Sidebar. Links with `aria-current="page"`; a click moves `aria-current` (and so the accent bar) at once, and a Back from the browser cache puts it back from the page's `data-page`.
- **Without JavaScript:** a `<noscript>` style hides the menu button and the collapse button, keeps the sidebar expanded and shows the menu inline in the sidebar's foot with only the clock row (the date label and "+30 d", which posts on its own); Theme and "Use latest data" need JavaScript and stay hidden. The working panels show open and their buttons hide.
- **Theme (in the menu):** `ground` well, 3px padding, 8px radius; 28px buttons (44px on phones), 13.5px 600 `muted`. A `kit` thumb (cream in dark, 6px radius) slides behind the checked option with GSAP and its label turns `mark-ink`. Inside the menu these are `role="menuitemradio"` with `aria-checked` in a `role="group"` (`#themeSeg`), not `aria-pressed` toggles. The old Detail group (`#modeSeg`, `html.is-expert`, the `tda-mode` key) is gone; a saved `tda-mode` value is deleted at boot.
- **Menu keyboard:** Enter or Space on the button opens the menu and focuses its first item; arrow keys, Home and End move through the items; Tab walks them and closes the menu when focus leaves it; Esc closes the date picker first (focus back to the date button), then the menu (focus back to the menu button). An outside click closes it. The date picker counts as inside the menu; while it is open Tab and Shift+Tab cycle through its buttons, so focus never falls out to the footer. When a clock change posts, the menu closes and focus goes to the menu button, not the page body.
- **Mini segmented control** (non-EU places: No cap, 0, 1, 2, 3): panel well with a 1px `line` border, 2px padding; `kit` thumb with cream text (cream thumb with deep navy text in dark). Changing it re-solves and, if the pick changes, re-hangs the shirts.
- **Mini segmented control states (Club rules):** the same control serves the non-EU cap, age range, foot, over-29 limit and free squad places. While its re-solve is in flight it dims to .7 opacity with a progress cursor and reverts to the previous option on an error. A locked control (squad places with no buying club) shows its buttons at .45 opacity with a not-allowed cursor and a one-line reason below. A hinted option (LaLiga's commonly cited 3 non-EU places) carries a 5px dot in its top right corner, filled when selected; it is a hint, not a rule.
- **Citizenship badge (`eu-badge`):** on the pick card, a 22px pill with a 1px `line` border and muted 12.5px text: "EU citizen, no place used" (a Cotonou (ACP) national counting as EU in LaLiga reads "Cotonou (ACP) national" instead); a non-EU player gets a `mark` border and ink text ("Scotland, uses 1 of 3 non-EU places"); an unrecorded citizenship gets a dashed border. A recorded citizenship leads with its country flag.

### Country flag (`.flag`)
- A 16 by 12px SVG (`m.flag(code, static)` in `partials/macros.html`), 2px radius, a 1px `line` ring drawn as `box-shadow` so a white flag keeps its edge on a light panel and the image keeps its full 16px. 6px after it (none inside a chip, whose gap spaces it); `vertical-align: -1.5px` centres it on the cap height of 13 to 15px text. Width and height are set on the `img` too, so it never shifts layout before it loads.
- Decorative: `alt=""`, because the country or league name is always printed beside it. It is never a status, a link or the only carrier of a fact.
- The SVGs are flag-icons 7.2.3 (MIT, `frontend/static/vendor/flags/`, LICENSE beside them), only the 194 codes the snapshot uses. SVG, not emoji: emoji flags render as two letters on Windows. Names with no flag of their own (Bonaire, French Guiana, Guadeloupe, Reunion, Saint-Martin, which flag-icons draws as the Dutch or French flag, and Chinese Taipei) get none rather than a wrong one (`backend/api/flags.py`).
- Only six places carry one: the citizenship badge; the league in the pick card's tagline (the pick only, wrapped with its name in a no-wrap span); the move line and the "Into X from each league" rows in "Will he settle in?" (the flags hang in a 22px gutter so the names form one column; the "Lower or uncovered leagues" row keeps the gutter empty); the Club rules source-league chips; the league quick answers in a clarification (a wrapped label wraps beside its flag); the player profile head (`player.html`), where a player's own page names his league on the clock date and his citizenships, one flag before each (the flag kept with the first word of the name in a no-wrap span, so a long league name wraps after it). Nowhere else: not the "Understood as" chips, the smaller hangers, the past movers, prose, or the rest of the profile (club path, seasons, plays like).
- Player photos: openly licensed Wikimedia Commons photos only (the player's Wikidata image; CC0, public domain, CC BY or CC BY-SA), always credited with author, licence and a link to the Commons page, with the date stated relative to the as-of date ("Taken Nov 2017, 4 years before 1 Jul 2022", "Taken May 2025, after this date", "Date unknown"). A photo is display only and never feeds the model, so its date never hides it. When there is no photo, or it fails to load, the kit shirt stands in (`macros.kit`: the `#shirt` symbol in `kit` with `kit-trim` trim, the player's initials in the number slot in Graduate, and on the player page's large tile his surname on the collar arc). Club crests appear only in the sidebar's club card (see Layout, Sidebar), from API-Football and credited; elsewhere flags are the visual cue for country and league.

### Peg rail and hanger (signature)
- **Rail:** 4px `rail` bar at the top of the shortlist. Each hanger has a peg (16px `navy-2` circle with a 3px `rail` ring), a 2px by 9px hook, then the shirt hung from `transform-origin: 50% 0` so it swings from the peg.
- **Shirt:** 100px wide (150px for the pick), `kit` fill, cream trim and lettering: surname on the collar arc, rank as the number.
- **Pick hanger:** the only hanger with a `panel` fill and `line` border (12px radius); shows name 23px, club, tagline (position, league, age, foot, nationality), the Graduate figure with a 17px 600 caption "chance to beat a typical left-back" and a "?", then three fact rows (label with "?", value, meta: price meter of the budget, value range meter with q10 and q90 labels and a tick at the estimate, minutes last season). Fact rows are 54px with a hairline above.
- **Other hangers:** name 15px, club, Schibsted figure 24px with "to beat the pool", and the three values only (no labels, no "?" on the figure).
- **Benched:** when the non-EU cap removes a player, the shirt turns `rail`, the number clears, text goes muted, the peg fades to 55%, and a paper tag rotated -4deg reads "Needs a non-EU place" in red trim text.
- **Mobile:** every hanger becomes a bordered panel card in the horizontal scroller.

### Help leaf ("?")
- A 22px circular button with an 18px outlined question-mark SVG in `faint`; hover and open turn it `kit` (cream in dark). It has an `aria-label` naming the term and `aria-expanded`.
- The leaf is a fixed dark card (`--pop-bg`, `--pop-ink` text, 1px `--pop-line`), max 320px (or viewport minus 32px), 12px radius, floating shadow, 14px by 16px padding: a 13px 700 heading, a plain-English body (14.5px, 1.5), and "Source: ..." in 12px `--pop-muted`. It positions below the button (above when there is no room), stays 16px inside the viewport, scrolls inside itself past the viewport height minus 24px, and closes on outside click, Escape, scroll, or a second press.
- **Simple and Expert tabs:** when the term has an Expert reading (the `q` macro's `expert`, every call today) the leaf widens to 360px (or viewport minus 32px) and opens with a segmented control above the heading: the same `ground` well and `kit` thumb as Theme, 28px buttons, `role="tablist"` with two `role="tab"` buttons, Simple selected on open. Simple is the plain body: no Greek letters, no jargon. Expert is 2 to 5 short practitioner lines naming the column, file or rule behind the number, with an optional formula line in the formula block style (mono 12.5px on `ground`, `line-2` border, 8px radius, wrapping). Both panels are `role="tabpanel"`; the source line stays under both.
- **Leaf keyboard:** opening it focuses the selected tab; Left and Right (and Home, End) switch tabs with a roving tabindex; Tab cycles between the tab and its panel inside the leaf; Escape closes it and returns focus to the "?". A leaf with no Expert text has no tabs and works as before.

### Question field and chips
- Auto-growing textarea from 52px, `panel` fill, 1px `line` border, 10px radius, 16px text; hover border `rail`; focus border `kit` with a 3px ring. Enter submits, Shift+Enter adds a line.
- **Example questions** (empty Ask): dashed 14px-radius chips. A click fills the question box and submits it through the Solve form, so Solve shows its spinner and every example is disabled (50%, `progress` cursor) until the answer lands; Enter in the box is ignored while an ask runs. Without JavaScript each example is a plain form post.
- "Understood as" chips: `panel`, 1px `line` border, 14px radius, 3px by 11px, 13.5px 500. An editable or memory-applied chip uses a dashed border.

### Date picker
- Menu item with a calendar icon and "12 Jun 2026", first in the clock menu. Opens a 300px `surface` dialog (it overlays the menu, left-aligned to the date button and kept 16px inside the viewport, above the button when the space below is short, as it is at the foot of the sidebar; focus lands on the selected day) (14px radius, floating shadow, 14px padding): month header with 32px prev/next buttons, Monday-first 7-column grid of 36px day buttons (8px radius, hover `ground`), the selected day in `kit` with cream text, the data-end day ringed in red trim, days after the data end disabled. Footer: "Data ends ..." and a "Latest data" button. Picking works on a pending date, as in the mockup: a day click, the quick steps ("-1 year", "-1 month", "+1 month", "+1 year", `.dp-q`, each disabled when it would pass the data end; a step to a shorter month keeps the last day) and "Latest data" only move the selection, and a line under the grid reads "New date: 2 Aug 2022" ("(no change)" while it equals the clock). "Save" (primary, disabled until the date changes) posts it through the clock form; "Cancel" and Esc close the picker without a change and return focus to the date button. Saving swaps the clock text and shows a toast. "+30 d" is disabled when it would pass the data end.

### Budget bar
- 30px tall: a 10px `line-2` track, a `kit` (cream in dark) used segment, a 2px by 24px `ink` cap line at the budget, and a dashed 10px ghost marking the best player the budget excluded, with 11.5px muted labels ("limit 15M", the excluded player's name) and a muted sentence under it.

### Pitch slot
- SVG pitch (420 by 260): `panel` turf, `rail` markings at 1.4px, other positions as 9px `line` circles, the requested zone as a `kit` rectangle at 14% opacity, and the pick as a 17px `kit` token with cream initials.

### Dot array (league move)
- A move line "From league" to "To league" with an arrow (dashed when the move changes league). Then a 25-column grid of 3px-gap dots, one per past mover, `kit` (cream in dark) for those who became regulars, `line` for the rest, with a `role="img"` label. Then the Figure Secondary percentage and "of N players who made this move became regulars".

### Club rules list
- 22px circular checks: `ok-soft` with `ok` tick when passed, `trim-soft` with a darker red when failed. Each rule has a 600 title, an optional visual (budget bar, mini segmented control) and a 13px muted explanation.

### Bar rows (backtest)
- Grid of 200px name, track, 64px value; 40px rows; 14px `line-2` track with a 7px radius. Fills: agent `kit` (cream in dark), clubs' real signings `club`, baselines `rail`. An optional 12px muted verdict sits under the track. Followed by an honest-read note with a `warn` triangle icon.

### Window strip (summer by summer)
- SVG dumbbell per summer: `line-2` gridlines at 60 to 90%, a 2px `rail` connector, the clubs' dot (`club`, r 6) and the agent dot (`kit`, cream in dark, r 7). Practice years (2018, 2019) sit under a `--hatch` shaded block labelled in the legend "Practice years, not in the headline". Narrow screens redraw at a 400 by 220 viewBox.

### Verdict line
- Beside the actions: "Why {Pick} first:" in 700 then a plain reason built from the numbers (value gap, playing chance, where the runner-up is stronger). When the sensitivity grid is split, a dashed `rail` close-call chip follows ("Close call: 5 of 12 tested weightings pick Rots") with its own "?".

### Toast
- Fixed bottom centre, `--toast-bg` fill with `--toast-ink` text, 12px radius, 12px by 18px padding, floating shadow, 14px text; optional underlined "Undo" button. Auto-hides after 5.2s.

### Confirm panel and approval
- Approve or Reject opens a full-width confirm panel inside the proposal (hairline above): a labelled textarea (optional note for approval; a required reason of at least 3 characters for rejection, kept with the decision), then Confirm and Cancel. The confirm button takes the primary or danger style to match.
- The proposal's mini rail shows the five shirts (64px pick, 46px others) on a 3px rail. Approving sends the shirts off the rail and a green "Sent to the club" tag appears; rejecting drops and dims them. The status pill changes (Waiting, Approved, Rejected, each with a dot and a word, never colour alone), the badge pops out, and a toast offers Undo.

### Pills, tables, Expert cards
- **Pills:** 24px, 12px radius, 12.5px 700 with a 7px dot: ok, warn, idle (`line-2` and muted), bad (`trim-soft`).
- **Tables:** 12.5px muted headers over a `line` rule, rows split by `line-2`; Runs rows are clickable and keyboard-selectable, with `ground` hover and a 3px `kit` inset bar on the selected row.
- **Expert cards:** panels padded 20px by 22px: formula block (mono on `ground`, `line-2` border, 8px radius) with a definition list; price/value scatter (rail points, hollow when over budget, pick filled `kit`, runner-up ringed `ink`, muted dashed budget line, faint diagonal); sensitivity grid of 46px cells (pick `kit`, runner-up dashed `rail`, other `warn-soft`, current setting outlined 3px `ink`); numbered sources; calibration plot; hatched sweep grid.

### Ask flow: empty state, clarification, progress
- **Empty Ask.** An intro panel: "Say what you need" with the three slots of a good question (position and age, budget, your league) as dashed fill-ins, a ghost rail of five dashed shirts beside it, and "Try one": four example rows (`EXAMPLE_QUESTIONS` in backend/api/context.py), each a mini pitch, the question, its kind and a "Solve" arrow. An example fills the question field and submits the Ask form.
- **Clarification.** The chips show what was understood; the missing slot is a dashed chip with an empty bar. A panel asks the one question (kick "One question before solving", the question as h2, why the agent needs it), quick answers as buttons (8, then "N more"), and a free-text answer with "Answer and solve". An aside lists what the agent has (green ticks) and what it still needs (dashed rings; other gaps marked "asked next"). Earlier answers in the same exchange show above as "asked" rows.
- **Progress.** A panel headed by the running step (aria-live) with the elapsed time on the right; the steps list on the left, "You asked" and "Your answer" in a paper card on the right (stacked on a phone). A step: a 24px ring (spinning mark arc while running, green tick when done, warn when failed), its label, its time, and a muted line with its count and its `tool_calls` row. Below, a ghost rail of five dashed shirts on the rail bar: "The shirts hang here as soon as the solver has chosen."
- **Summary and steps.** Above a finished rail: a tick, "Answered in X s, N steps, run R-xxxx", and a "Show the steps" text button that eases the same steps list open and closed.

### Charts on the face
Server-drawn SVG (geometry in `backend/api/context.py`), three drawings per chart (1120, 680, 340 units across) so text renders at 11 to 13px; the plot's own width picks one with container queries. Ink and mark only: dots in `--rail`, the pick filled `--mark` with a halo, the runner-up a hollow `--ink` ring, over-budget players paler, the budget a dashed line, beyond the money left a `--hatch` band. Labels carry a `--panel` halo stroke and are placed to clear the marked dots, the line and each other. Red (`--trim`) never appears in a chart.
- **Best deals within your budget.** Score (EUR) up, price (log) across, cut just past the budget with over-budget players stacked in a strip ("over", "+N"); a switch shows them on a widened axis, each dot gliding from its old place. A lede names the pick and the runner-up with their scores. Tooltip: the score split (value in 2 years, fee, minutes bonus, risk, plays regularly) and its source. Top 10 as a table under a disclosure. squad_fill: two panels side by side, each cut at the money left after the other pick.
- **What more money buys.** The best score at each re-solved budget as a step line; the asked budget a filled dot on a dashed "Your budget" line; points where the pick changes are labelled with surnames. Hover or drag snaps to the nearest budget; arrow keys step; a card per budget below names the pick (surnames, "same pick").
- **Our squad at this position.** Players at the position with a share-of-minutes bar (the signing first, "new"); each departure's figures (sale fee, value in 2 years, league minutes, score of the move, each with its source); the registration list as a grid of cells, the departure struck through and marked sold or loaned, the signing in `--ok-soft`.
- **Pick card.** One line under the value figure: "Low end EUR X, below his EUR Y fee".
- **Linked selection.** Clicking a player (dot, table row, squad row, step card, hanger) rings him everywhere and dims the rest to .16; Esc clears. Tooltips follow the pointer, pin on tap, and open on keyboard focus.

### Motion
GSAP 3.12.5 with the Flip plugin. Every duration passes through `const T = s => RM ? 0 : s`, where `RM` is `matchMedia('(prefers-reduced-motion: reduce)').matches`; the CSS also disables animations and transitions under reduced motion. Figures count up by tweening a plain object (`{v: 0}`) and writing `Math.round(o.v) + '%'` in `onUpdate`.

| Moment | Spec |
|---|---|
| Re-hang (non-EU change moves the pick) | `Flip.from(state, {duration: .8, ease: 'expo.inOut', nested: true, absolute: false, scale: false})` over hangers, shirts and figures; then shirts from a random -7 to 7deg to 0, 1.4s `elastic.out(1, 0.35)`, delay .3, stagger .04; pick figure counts up 1.2s `expo.out`; verdict fades up 6px, .5s `power2.out`, delay .5 |
| Solve | hangers lift 10px and fade to .25, .35s `power2.in`, stagger .05; reorder; drop back .6s `expo.out`, stagger .07; shirts swing from a random -9 to 9deg, 1.5s `elastic.out(1, 0.3)`, stagger .05 |
| First load | shirts swing from -8, 6, -5, 7, -6deg, 1.8s `elastic.out(1, 0.3)`, stagger .08, delay .15; pick figure counts up |
| Why band redraw | pitch token scales in .7s `back.out(2)`; dots scale in .4s `power2.out`, stagger .004; budget used grows from the left, .9s `expo.out` |
| Show the working | working block height 0 to auto, .7s `expo.out`; cards fade up 16px, .6s `expo.out`, stagger .06; collapse .45s `power3.inOut`; the button label eases between "Show the working" and "Hide the working"; the block stays open across a re-solve, reveal or clock change |
| Views | old view out 6px up, .16s `power2.in`; new view in from 10px, .45s `expo.out` |
| Sidebar collapse | width 248px to 76px and back, .22s `cubic-bezier(.2,.8,.2,1)` (the duration is set through `T(s)`, so 0 under reduced motion); rail tooltips fade in from 4px, .12s |
| Clock menu | in from 6px left of its place with scale .98 (from 6px above, no scale, for the phone sheet), .3s `expo.out`, origin bottom left; out 4px, .16s `power2.in`; chevron turns 180deg, .3s `expo.out`, back .25s `power2.out` |
| Club drawer | scrim fades in .2s `power1.out`; drawer in from 32px right, .32s `expo.out`; out 24px, .18s `power2.in` |
| Segmented thumbs | slide .45s `expo.out` |
| Help leaf | in from 6px with scale .97, .32s `expo.out`; out .18s `power2.in`; tab switch: thumb slides .45s `expo.out`, leaf height eases to the new panel .4s `expo.out` while it re-places beside its button, panel fades up 4px, .3s `expo.out` |
| Date picker | in from 8px with scale .98, .35s `expo.out`; out .16s `power2.in`; month slide 16px, .12s out, .3s `expo.out` in; clock text swaps .15s out, .35s `expo.out` in |
| Theme switch | main dims to .25 in .15s `power1.in`, returns in .35s `power2.out` |
| Queue intro | mini shirts swing from a random -12 to 12deg, 1.4s `elastic.out(1, .3)`, stagger .05 |
| Approve | shirts tilt -6deg, .18s `power1.out`, stagger .03; slide 320px right and fade, .7s `expo.in`, stagger .05; "Sent to the club" rises 8px, .4s `power2.out`; badge scales out .3s `back.in(2)` |
| Reject | shirts drop 10px to .35 opacity, .6s `power2.inOut`, stagger .04 |
| Undo | shirts return .6s `expo.out`; badge scales in .4s `back.out(2)` |
| Confirm panel | open height .5s `expo.out`; close .3s `power2.inOut` |
| Toast | in from 16px, .4s `expo.out`; out .25s |
| Charts | backtest figure counts up 1.2s `expo.out`; bars grow 1.1s `expo.out`, stagger .07; strip connectors .6s `expo.out`, dots .5s `back.out(2)`; scatter dots .5s `back.out(2)`, random stagger .008; calibration line draws 1.2s `expo.out`; trace bars .7s `expo.out`, stagger .05 |
| Progress | panel fades up 8px, .35s `expo.out`; each poll replaces only the step rows that changed; a step's tick scales in from .6, .35s `back.out(2.5)`; the running ring spins linearly; the elapsed time counts in tenths |
| Show the steps | the steps panel height 0 to auto with fade, .45s `expo.out`; closes .35s `power2.in`; the label swaps between "Show the steps" and "Hide the steps" |
| Face charts | on entering view: the money step line draws, dots grow from r 0; the over-budget switch moves each dot from its old place to its new one |
| CSS hovers | colour and background .2s; segmented label colour .25s; shirt fill .4s; button press .15s |

**The Re-hang Rule.** When the ranking changes, the shirts re-hang: Flip carries each shirt and figure to its new place, then the shirts swing on their pegs with an elastic ease and settle. Ranks never swap in place.

**The Eased Everything Rule.** No state change snaps: opening, closing, reordering, view and clock-text swaps, and chart entrances are GSAP tweens on `expo`, `power`, `back` or `elastic` eases. The busy spinner (linear rotation) and native scroll snapping on the mobile rail are not state changes and are exempt.

**The Zero Duration Rule.** Every GSAP duration goes through `T(s)`, so reduced motion sets every duration to 0 and lands each state instantly with the same final layout.

**The Sent Not Stamped Rule.** Approval is shown as the shirts leaving the Queue rail and a "Sent to the club" tag appearing. No rubber stamps, seals or ink marks.

## Do's and Don'ts

### Do:
- **Do** keep red trim to the SIMULATED CLOCK strip and alerts (badge, bench tag, destructive reject, Rejected pill, failed rule, data-end ring).
- **Do** draw "Clubs' real signings" in `club`, the runner-up in `ink`, baselines in `rail`, and the agent or pick in `kit` (cream in dark).
- **Do** keep shirts navy in both themes with cream collar, cuff trim and lettering, and flip thin data marks and bare figures to cream in dark.
- **Do** use Graduate only for the shirt print, and Plus Jakarta Sans 800 (`.kit`) for the one big figure per screen.
- **Do** give every technical term a "?" help leaf with a Simple tab in plain English, an Expert tab with the formula as the code applies it, and a "Source:" line, reachable by keyboard.
- **Do** keep the page plain for the sporting director and put the formal problem, scatter, sensitivity grid, sources, calibration and sweep behind "Show the working"; keep "Why these numbers" always visible.
- **Do** ease every state change with GSAP and route every duration through `T(s)`; count figures up from a plain object.
- **Do** re-hang the shirts (Flip plus elastic swing) whenever the ranking changes.
- **Do** pair every status colour with a word and a dot (Waiting, Approved, Rejected).
- **Do** port both dark blocks: the `prefers-color-scheme` media block and `[data-theme="dark"]`.

### Don't:
- **Don't** use red for a chart series, a brand accent or decoration.
- **Don't** set `tabular-nums` on running text; keep it to `.kit` and right-aligned value columns.
- **Don't** set any figure, heading or label in Graduate.
- **Don't** stack shadows on panels: a panel carries only the flat `--card-shadow`; `--shadow` is for floating layers and the pick's shirt.
- **Don't** let any state change snap, and don't add a duration that bypasses `T(s)`.
- **Don't** show approval with rubber stamps or seals.
- **Don't** hide a technical term without its "?" leaf, or write help text without a source.
- **Don't** use em dashes in any copy.
- **Don't** invent another logo. The sidebar carries the Transfer Desk wordmark (two arrows passing on a `kit` square); the shirt silhouette stays the product's figure in the content.
