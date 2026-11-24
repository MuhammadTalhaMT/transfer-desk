---
name: Transfer Decision Agent control panel
description: A sporting director's workbench where each recruitment problem is a numbered album slot and the solver's pick is the sticker placed in it.
colors:
  paper: "#edf0f3"
  sheet: "#ffffff"
  sheet-2: "#f5f7f9"
  ink: "#15181e"
  ink-2: "#464d5a"
  ink-3: "#5c6472"
  rule: "#d6dbe2"
  rule-2: "#b8bfc9"
  slot-line: "#7a8392"
  claret: "#6e1f36"
  claret-2: "#85283f"
  on-claret: "#fbf0f2"
  on-claret-2: "#e6c3cd"
  accent-soft: "#f6e8ec"
  sim: "#f2c14e"
  on-sim: "#1d1606"
  ok: "#1c7347"
  ok-soft: "#e1f1e7"
  warn: "#875200"
  warn-soft: "#faeed5"
  err: "#b0301c"
  err-soft: "#fbe5e0"
  chart-pick: "#a3294f"
  chart-runner-up: "#2a78d6"
  chart-s3: "#16936a"
  chart-s4: "#a87200"
  chart-s5: "#6250d6"
  chart-s6: "#d4571f"
  chart-pool: "#848c99"
  chart-grid: "#e7eaee"
typography:
  body:
    fontFamily: "Archivo, ui-sans-serif, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: 1.45
  figure-xl:
    fontFamily: "Archivo, ui-sans-serif, system-ui, sans-serif"
    fontSize: "38px"
    fontWeight: 820
    lineHeight: 1
    letterSpacing: "-0.01em"
  slot-number:
    fontFamily: "Archivo, ui-sans-serif, system-ui, sans-serif"
    fontSize: "26px"
    fontWeight: 850
    lineHeight: 1
  pick-name:
    fontFamily: "Archivo, ui-sans-serif, system-ui, sans-serif"
    fontSize: "26px"
    fontWeight: 780
    lineHeight: 1.1
    letterSpacing: "-0.012em"
  page-heading:
    fontFamily: "Archivo, ui-sans-serif, system-ui, sans-serif"
    fontSize: "24px"
    fontWeight: 750
    letterSpacing: "-0.01em"
  section-label:
    fontFamily: "Archivo, ui-sans-serif, system-ui, sans-serif"
    fontSize: "13px"
    fontWeight: 800
    letterSpacing: "0.07em"
  figure:
    fontFamily: "Archivo, ui-sans-serif, system-ui, sans-serif"
    fontSize: "18px"
    fontWeight: 680
  label:
    fontFamily: "Archivo, ui-sans-serif, system-ui, sans-serif"
    fontSize: "12.5px"
    fontWeight: 500
  chart-tick:
    fontFamily: "Archivo, ui-sans-serif, system-ui, sans-serif"
    fontSize: "12px"
    fontWeight: 400
  mono:
    fontFamily: "ui-monospace, SF Mono, Menlo, Consolas, monospace"
    fontSize: "12px"
    fontWeight: 400
rounded:
  tag: "4px"
  control: "6px"
  card: "8px"
  slot: "10px"
  chip: "11px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "16px"
  lg: "28px"
  gutter: "32px"
components:
  button-primary:
    backgroundColor: "{colors.claret}"
    textColor: "{colors.on-claret}"
    rounded: "{rounded.control}"
    padding: "0 14px"
    height: "36px"
  button-primary-hover:
    backgroundColor: "{colors.claret-2}"
  button-default:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0 14px"
    height: "36px"
  button-quiet:
    backgroundColor: "transparent"
    textColor: "{colors.ink-2}"
    rounded: "{rounded.control}"
    height: "36px"
  input:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "8px 10px"
  chip-ok:
    backgroundColor: "{colors.ok-soft}"
    textColor: "{colors.ok}"
    rounded: "{rounded.chip}"
    height: "22px"
  chip-warn:
    backgroundColor: "{colors.warn-soft}"
    textColor: "{colors.warn}"
    rounded: "{rounded.chip}"
    height: "22px"
  chip-err:
    backgroundColor: "{colors.err-soft}"
    textColor: "{colors.err}"
    rounded: "{rounded.chip}"
    height: "22px"
  tag:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink}"
    rounded: "{rounded.tag}"
    padding: "1px 7px"
  slot-tab:
    backgroundColor: "{colors.claret}"
    textColor: "{colors.on-claret}"
    typography: "{typography.slot-number}"
    height: "36px"
  sticker:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
  band:
    backgroundColor: "{colors.claret}"
    textColor: "{colors.on-claret}"
    height: "56px"
---

# Design System: Transfer Decision Agent control panel

Recorded from the shipped build in `frontend/static/app.css` and `frontend/templates/`, 24 Nov 2026. Where the direction contract (`frontend/.impeccable/surfaces/templates-ask-html.md`) and the build differ, this file follows the build.

## Overview

**Creative North Star: "The sticker album"**

A recruitment problem is printed as a page of numbered slots. Each slot is a dashed frame with its number and position code; the solver's pick is a white sticker placed inside the frame, with a claret number tab. An empty slot stays dashed and prints what blocked it. Everything else on the page (the parsed Spec, the pool scatter, the value ranges, the formal problem, the sensitivity grid, the sources) is the apparatus that justifies the sticker.

This is an Operate surface for one expert reader. Brand lives in the claret shell band, the slot grammar, and Archivo's width axis; the rest is quiet, tabular and cited. Every figure carries a source mark that opens its table, key, as-of date and data version.

**Key Characteristics:**
- Cool album-paper ground, white sheets, ink text; claret is the only brand colour and it means "the album" (band, slot tabs, primary actions).
- One family, Archivo, ranked by weight, width and case rather than by many sizes.
- Numbers are tabular in columns and proportional in hero figures, and each one has a source mark.
- Charts are server-rendered SVG with one validated categorical palette and a table view.
- The SIMULATED CLOCK strip is a full-width amber band whenever the clock is not today.

## Colors

### Primary
- **Claret** (`#6e1f36`, dark `#4f1626`): the shell band, slot number tabs, primary buttons, the rank chip of the pick in tables. Hover `#85283f`. Text on claret is `#fbf0f2`, secondary `#e6c3cd`.

### Neutral
- **Album paper** (`#edf0f3`, dark `#0e1014`): page ground. Cool, never cream.
- **Sheet** (`#ffffff`, dark `#171a20`) and **sheet-2** (`#f5f7f9`, dark `#1d2128`): cards, stickers, the runner-up swap.
- **Ink** ramp `#15181e` / `#464d5a` / `#5c6472`: primary text, labels, muted text. All three pass 4.5:1 on sheet and paper.
- **Rules** `#d6dbe2` / `#b8bfc9`, and **slot line** `#7a8392` for the dashed frames.

### State
- **Simulated clock** amber `#f2c14e` with `#1d1606` text. Used only for the clock strip and the queue count.
- **Ok / warn / err** `#1c7347` / `#875200` / `#b0301c`, each with a soft fill. Always paired with a glyph and a word in a chip.

### Chart roles
Validated with the dataviz palette checker against white (light) and `#171a20` (dark), all checks passing: pick / agent `#a3294f` (dark `#e0668c`), runner-up / actual signing `#2a78d6` (`#3987e5`), then `#16936a` (`#199e70`), `#a87200` (`#c98500`), `#6250d6` (`#9085e9`), `#d4571f` (`#d95926`) in that fixed order. Worst adjacent CVD separation is dE 9.5 light, 8.4 dark. Every mark clears 3:1 against its surface (WCAG 1.4.11): the lowest light series is `#16936a` at 3.88:1 on white, pool dots `#848c99` 3.39:1 (dark `#67707e`, 3.48:1), alternative bands `#7d8592` 3.72:1. Grid `#e7eaee` (`#252a32`) is decoration and stays below 3:1 on purpose. Every chart also has a table view, and backtest gaps are drawn, never dropped.

### Named Rules
**The One Claret Rule.** Claret means the album: band, slot tab, primary action. Band claret is never a chart fill or a state; the pick series uses its brighter relative #a3294f so the pick reads as the album's own.
**The Paired State Rule.** A state colour never appears without its glyph and its word.

## Typography

**Family:** Archivo (Google Fonts, variable, width 62 to 125, weight 100 to 900), with `ui-monospace` for keys, hashes and LP text.

### Hierarchy
- **Figure XL** 38px / 820 / width 80%: the calibrated confidence on a sticker. Proportional numerals.
- **Slot number** 26px / 850 / width 72%: the number in a slot tab and the proposal catalogue number.
- **Pick name** 26px / 780 / width 88%.
- **Page heading** 24px / 750 / width 88%.
- **Figure** 18px / 680, tabular: price, EV, fit, objective on a sticker.
- **Section label** 13px / 800 / uppercase / tracking 0.07em / width 92%, set on a 2px ink rule: "Understood as", "Shortlist", "Formal problem". It is the heading of its section, never a label above another heading.
- **Body** 15px / 400 / 1.45. **Labels** 12.5px / 500 in ink-2. **Chart ticks** 12px. Nothing ships below 12px.

### Named Rules
**The Width Axis Rule.** Rank with width and weight before size: condensed heavy for numbers and names, normal width for prose.
**The Tabular Column Rule.** Figures in tables, totals and timelines use tabular lining numerals; hero figures use proportional numerals.

## Layout

- Max width 1600px, 32px gutters (16px on phones).
- Ask page: query bar full width; below it a 290px Spec column (sticky on desktop) beside the answer. The answer opens with the hero: slots (330 to 410px) beside the pool scatter, then value ranges, explanation, shortlist, formal problem with the sensitivity grid, and rigor.
- Queue: proposal list beside a watches column. Runs: totals strip over a table. Run detail: totals, timeline, then tool calls.
- Breakpoints: 1240px (hero stacks), 1080px (band wraps to two rows), 1000px (side columns stack; the Spec becomes a two-column sheet), 760px (phone), 520px (minor chart ticks hidden).

## Elevation & Depth

Flat by default. Two shadows only: the **sticker** shadow, which lifts a filled sticker off its dashed frame, and the **popover** shadow for citation popovers. Cards use a 1px rule, not a shadow.

### Named Rules
**The Only Lift Rule.** The sticker is the only element that floats. A second floating card on the page competes with the pick.

## Shapes

Radii: 4px tags, 6px controls and stickers, 8px cards, 10px slot frames, 11px chips. Slot frames are 1.5px dashed `slot-line`; a filled frame dims its dash to `rule-2` so the sticker leads. Chart bars are at most 24px wide with a 3px rounded data end and a square baseline.

## Components

### Buttons
Default (sheet, 1px rule-2 border), primary (claret), quiet (transparent until hover), danger (err, reject confirmation only). 36px tall, 6px radius, 14px / 600. The ask bar's submit is 52px tall.

### Chips
22px pills: glyph plus word, coloured by state (ok, warn, err, run, pending). Used for run status, proposal status, Spec status, solver status, reveal hit or miss.

### Cards / Containers
White sheet, 1px rule, 8px radius. Error, warning and infeasible cards use the soft state fill with no border stripe.

### Inputs / Fields
Sheet background, 1px rule-2 border, focus ring is a 3px accent-soft halo with a pick-colour border.

### Navigation
The claret band: brand mark and name, tabs (Ask, Queue with a pending count, Backtest, Runs) underlined 3px in on-claret when current, the clock form, and the data version.

### Slot and sticker (signature)
`article.slot` is a dashed frame. Filled: a claret tab (number, position, budget cap), then the sticker: name, club, age, foot, id; confidence as a figure plus a 20-cell icon array ("about k in 20"); a 2x2 grid of price, EV, fit and objective; the value interval in EUR; the reveal block when revealed; actions. Empty: the tab is dashed and the body prints "Unfilled" with the binding constraints.

### Citation mark
A 12px page glyph after each figure, built as a button. Hover, focus or click opens a popover with the matching rows (table, key, as-of date, data version); Esc closes it. A figure no dataset row produces directly (model output, solver output, the price proxy, backtest figures) shows its derivation instead, never another figure's rows. The popover text stays in the DOM, visually hidden when closed, so screen readers read it after the button. On phones it opens as a fixed bottom sheet.

### Charts
Pool scatter (log-log price against EV, budget line, over-budget zone, EV = price diagonal, pick and runner-up labelled), value-range rows (q10 to q90 band, median tick, price diamond, actual ring after reveal), confidence icon array, sensitivity grid (lambda by kappa, changed cells marked), grouped columns with a fixed y-axis column, reliability plot with bin counts, tool-call timeline. Every mark has a `<title>` source; every chart has a table view.

## Do's and Don'ts

### Do:
- **Do** print the parsed problem before the answer, and the binding constraint inside an empty slot.
- **Do** put a source mark on every figure and a table view under every chart.
- **Do** show the SIMULATED CLOCK strip whenever the clock is not today.
- **Do** assign chart hues in the fixed order above; the pick is always the first series.

### Don't:
- **Don't** use band claret (#6e1f36) as a chart fill or a state colour.
- **Don't** add a label above a heading; the slot tab is the only label that sits on top of a name, because it is the slot itself.
- **Don't** use a coloured side stripe on cards; use the soft state fill.
- **Don't** add a second floating card next to the sticker.
- **Don't** set text below 12px.
