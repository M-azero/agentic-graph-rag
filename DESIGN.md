---
name: Graph RAG
description: A document assistant that shows its work, drawn as a narrowband photograph of a nebula.
colors:
  exposure-void: "rgb(5 10 15)"
  exposure-plate: "rgb(12 19 26)"
  exposure-plate-raised: "rgb(20 30 39)"
  exposure-hairline: "rgb(168 196 206)"
  exposure-ink-strong: "rgb(236 243 244)"
  exposure-ink-body: "rgb(194 208 213)"
  exposure-ink-muted: "rgb(132 152 161)"
  exposure-starlight: "rgb(242 247 245)"
  exposure-oiii: "rgb(9 179 166)"
  exposure-halpha: "rgb(211 136 36)"
  exposure-sii: "rgb(213 99 143)"
  exposure-positive: "rgb(140 214 150)"
  exposure-caution: "rgb(230 200 110)"
  exposure-danger: "rgb(255 112 92)"
  negative-void: "rgb(236 239 235)"
  negative-plate: "rgb(250 251 249)"
  negative-plate-raised: "rgb(230 234 231)"
  negative-hairline: "rgb(14 26 32)"
  negative-ink-strong: "rgb(10 20 26)"
  negative-ink-body: "rgb(38 52 60)"
  negative-ink-muted: "rgb(88 104 112)"
  negative-starlight: "rgb(12 22 28)"
  negative-oiii: "rgb(0 143 134)"
  negative-halpha: "rgb(156 89 6)"
  negative-sii: "rgb(165 47 99)"
  negative-positive: "rgb(28 116 62)"
  negative-caution: "rgb(132 96 6)"
  negative-danger: "rgb(190 46 36)"
typography:
  display-wide:
    fontFamily: "Archivo Variable, Archivo, system-ui, sans-serif"
    fontSize: "3.6rem"
    fontWeight: 600
    lineHeight: 1.02
    letterSpacing: "-0.03em"
    fontVariation: "'wdth' 125"
  display:
    fontFamily: "Archivo Variable, Archivo, system-ui, sans-serif"
    fontSize: "40px"
    fontWeight: 640
    lineHeight: 1.1
    letterSpacing: "-0.022em"
    fontVariation: "'wdth' 118"
  title:
    fontFamily: "Archivo Variable, Archivo, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 600
    lineHeight: 1.6
    fontVariation: "'wdth' 110"
  body:
    fontFamily: "Archivo Variable, Archivo, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: 1.6
  label:
    fontFamily: "Archivo Variable, Archivo, system-ui, sans-serif"
    fontSize: "11px"
    fontWeight: 500
    lineHeight: 1.36
  mono:
    fontFamily: "ui-monospace, SFMono-Regular, Cascadia Code, Menlo, monospace"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.5
rounded:
  sm: "6px"
  md: "9px"
  lg: "12px"
  xl: "16px"
  full: "9999px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "16px"
  lg: "20px"
  xl: "32px"
components:
  button-primary:
    backgroundColor: "{colors.exposure-starlight}"
    textColor: "{colors.exposure-void}"
    rounded: "{rounded.md}"
    padding: "0 14px"
    height: "36px"
  button-secondary:
    backgroundColor: "{colors.exposure-plate-raised}"
    textColor: "{colors.exposure-ink-strong}"
    rounded: "{rounded.md}"
    padding: "0 14px"
    height: "36px"
  button-ghost:
    textColor: "{colors.exposure-ink-muted}"
    rounded: "{rounded.md}"
    padding: "0 14px"
    height: "36px"
  input:
    backgroundColor: "{colors.exposure-plate}"
    textColor: "{colors.exposure-ink-strong}"
    rounded: "{rounded.md}"
    padding: "0 12px"
    height: "40px"
  plate:
    backgroundColor: "{colors.exposure-plate}"
    rounded: "{rounded.xl}"
    padding: "20px"
  chip:
    textColor: "{colors.exposure-ink-body}"
    rounded: "{rounded.full}"
    padding: "2px 8px"
    typography: "{typography.label}"
  send-button:
    backgroundColor: "{colors.exposure-starlight}"
    textColor: "{colors.exposure-void}"
    rounded: "{rounded.full}"
    size: "32px"
---

# Design System: Graph RAG

## Overview

**Creative North Star: "Narrowband Astrophotography"**

The interface is a long exposure of a nebula taken through three narrowband filters. Each filter records one emission line, and each line stands for one way the assistant searches: OIII teal is meaning (the vector search), H-alpha amber is connections (the graph search), SII rose is exact terms (the keyword search). When the three are fused, the result is starlight, so starlight is the brightest thing on any screen: the primary action, the focus ring, the fused answer. The colours are data. They appear where a search leg is working or where its results are shown, and nowhere for decoration.

Two exposures of one sky make the two themes. The dark theme, **Exposure**, is the processed image: deep space with emission gas in the margins. The light theme, **Negative**, is the glass-plate negative astronomers measured from: clear emulsion with the sky printed dark, so stars and primary actions invert to ink. Over either sky, the work happens on **plates**: solid panels with a hairline edge and an offset shadow. Nothing is frosted glass and nothing glows.

Motion tells the run. A stage that starts working ignites as a star with diffraction spikes, then settles to a steady point. Streamed text is set slightly dim while it is a draft and brightens to full contrast once the output guard confirms it. A withdrawn draft blurs and collapses away. The WebGL nebula behind the page pulses faintly in the colour of each search as it runs.

**Key Characteristics:**
- Three emission colours, each tied to one search leg; starlight for what is fused and for primary actions.
- Solid plates over a living nebula; the calm reading column sits in a darker band of gas.
- Archivo Variable throughout, with its width axis carrying hierarchy (wide cuts for display, normal width for reading).
- Streaming is visible: stages light up, drafts develop, and confirmed text is fixed.
- Every chart colour is validated for both themes and colour-blind separation.

## Colors

A near-black sky (or its printed negative) with three emission lines and one starlight. The values are stored as RGB channel triplets in `frontend/src/index.css` so Tailwind's alpha modifier works. The frontmatter is normative.

### Primary
- **Starlight** (`exposure-starlight` / `negative-starlight`): primary buttons, the send button, focus outlines, the caret, a selected star. It is the fused result of the three lines, so it marks what the person acts on or what the run concluded.

### Secondary
- **OIII Teal** (`exposure-oiii` / `negative-oiii`): the vector search, "Meaning". It is used on its star, its filament, its timeline bar, the "Questions" series in charts and text selection.
- **H-alpha Amber** (`exposure-halpha` / `negative-halpha`): the graph search, "Connections", and graph-building stages of an ingest (extract, connect). It is also the "Documents read" chart series.

### Tertiary
- **SII Rose** (`exposure-sii` / `negative-sii`): the keyword search, "Exact terms". It is also used for the nebula pulse when the guard withholds an answer.

### Neutral
- **Deep Space / Clear Emulsion** (`*-void`): the page behind everything; the nebula is drawn on it.
- **Plate** (`*-plate`): every working surface.
- **Raised Plate** (`*-plate-raised`): user message bubbles, a cited source, secondary buttons.
- **Hairline** (`*-hairline`): borders and tracks, always at low alpha (6–30%), never solid.
- **Ink Strong / Body / Muted** (`*-ink-*`): headings and figures; reading text; captions, hints and axis labels.
- **Positive / Caution / Danger**: status only, always paired with words ("Close to the limit.", "Limit reached.") or an icon.

### Named Rules
**The Emission Line Rule.** OIII, H-alpha and SII mean their search and nothing else. A teal button, an amber heading or a rose badge is a defect. If a colour cannot answer "which search is this?", it is ink or starlight.

**The Starlight Rule.** One element per view wears solid starlight: the primary action. Selection, focus and the running stage borrow it as an outline or a glint, never as a filled block.

**The Validated Series Rule.** The three lines are also the categorical chart palette, re-stepped to pass the dataviz validator (lightness band, chroma floor, colour-blind separation, 3:1 on the plate) in both themes. Any change to these values goes through the validator first.

**The Ink Rule.** Text never wears a series colour. Values, labels and legends stay in ink; a coloured dot beside them carries the identity.

## Typography

**Display Font:** Archivo Variable at 118–125% width
**Body Font:** Archivo Variable at normal width
**Label/Mono Font:** system monospace, only for code, source paths and payload keys

**Character:** One family, with its width axis doing the work two families usually do. The wide cuts read like lettering on an observatory plate; the normal width reads quietly at length.

### Hierarchy
- **Display Wide** (600, 2.5rem on phones, 3.25rem from 640px, 3.6rem from 1280px; 1.02; 125% width): the landing hero only.
- **Display** (640, 40px desktop / 32px phone, 1.08–1.1, 118% width): section headings on the landing; page titles in the app (Pipeline, Account) and the chat intro.
- **Title** (600, 15px, 110% width): panel titles.
- **Body** (400, 15px/24px): answers, descriptions and forms. Answers are capped at 68ch, landing ledes at 60ch.
- **Label** (400–500, 11–13px): captions, readouts, chips, axis ticks and hints. They are set in sentence case, never tracked capitals.

### Named Rules
**The Width Axis Rule.** Hierarchy comes from width and weight, not from a second typeface. Mono marks only literal machine text (paths, code, payload keys).

**The Tabular Rule.** Every number that updates in place (durations, counts, token totals, scores) is tabular, so a live readout never jitters.

## Layout

The app is a fixed shell with a header, a scrolling content area and up to two side panels. Chat keeps a centred reading column with the thread list on the left (a sheet on phones) and the documents panel on the right, which slides in from the right and becomes an overlay below 1024px. The Pipeline page is a full-bleed sky under the header: the run is a radial star map, and the title, the dock, the zoom controls and the detail plate float over it (see Run Sky). Account is a 1024px column: a hero figure beside the limits, then recent runs, then keys and devices, then password.

The landing page scrolls on the window. Each section is exactly one screen (min-height 100svh), its content centred vertically, inside a 1200px container with 20px (phone) or 32px gutters. Left and right content edges are always equal.

Spacing follows a 4px grid. Plates use 20px padding, rows inside them 8–16px, and sections stack at 16–24px.

On a phone, the run strip names only the stage that is working. The run sky stops shrinking at a size where the stages still read, centred on the question; the rest is a drag away. Star names sit above or below their stars, and the detail rises as a sheet over the dock.

## Elevation & Depth

Depth comes from the sky behind and solid plates in front. There are only two shadows, both cast downward and both coloured by the theme's shade tone, so they read as weight rather than glow.

### Shadow Vocabulary
- **Panel** (`box-shadow: 0 1px 0 rgb(var(--line) / 0.06) inset, 0 18px 40px -24px rgb(var(--shade) / 0.7)`): every plate at rest.
- **Lift** (`box-shadow: 0 24px 64px -20px rgb(var(--shade) / 0.85)`): the one plate that stands above the page: the auth card, the landing's app frame, overlays.

### Named Rules
**The No Glass Rule.** No backdrop blur, no translucent panels, no glowing borders. A plate is opaque; the nebula is seen around it, never through it.

## Shapes

Gently rounded rectangles for surfaces (16px for plates, 9px for controls, 6px for small items) and full pills for chips, mode and model selectors and the send button. Borders are hairlines at low alpha. The signature form is the **star**: a filled point with six diffraction spikes at 60° and two shorter struts (the JWST 6+2 pattern) while it works. A hollow ring means idle, a dashed ring means skipped and a solid point means done.

## Components

### Buttons
- **Shape:** gently rounded (9px), 32/36/44px tall for small, medium and large.
- **Primary:** solid starlight with void ink. It moves down 1px when pressed.
- **Secondary:** raised plate with a hairline border that strengthens on hover.
- **Ghost:** muted ink, with a faint hairline fill on hover.
- **Danger:** danger outline and text, with a 10% danger fill on hover.
- **Copy:** buttons are named with a verb and an object: "Create key", "Open the app", "Inspect this run".

### Chips
- **Style:** pill, hairline fill at 7%, body ink, 11–12px. File names in sources, modes on the landing, pickers in the composer.

### Cards / Containers (plates)
- **Corner Style:** 16px.
- **Background:** plate, or raised plate for nested emphasis.
- **Shadow Strategy:** Panel, or Lift for the single raised plate (see Elevation & Depth).
- **Border:** hairline at 10%.
- **Internal Padding:** 20px.

### Inputs / Fields
- **Style:** plate background, hairline border at 15%, 9px radius, 40px tall.
- **Focus:** border shifts to starlight at 60%, and the global focus outline is a 2px starlight ring.
- **Error / Disabled:** errors are shown in words under the field; disabled fields fade to 60%.

### Navigation
- **Style:** a wordmark (the star mark and the product name), then Chat, Pipeline and Account as pills. The active pill sits on a hairline fill. On the right are a three-way theme switch (Exposure, Plate, System) and the account menu. On a phone, the wordmark collapses to the star mark.

### Run Strip (signature)
- **Form:** a horizontal filament of stations (Screen, Relevance, Agent, Search, Fuse, Rerank, Cite and Guard, with Review when the review loop runs). Search opens into three small stars, one per emission line, joined by bowed filaments.
- **Behaviour:** a station ignites (spikes scale from 90% to 100% and twinkle) when its step starts, then settles to a solid point. Readouts appear when it finishes ("top 0.82", "22 hits", "18 fused"). The caption gives the stage count, the time and the tokens, with a link to the inspector.

### Nebula Diagram (signature)
- **Form:** the landing page's picture of the pipeline as a star field. A star's radius follows how long its stage worked, and soft gas in the stage's channel colour sits behind it. Filaments light once their target has run, and a running target gets a travelling dash. Backward edges arc over the top.
- **Behaviour:** select a star to open its inspector. When fitted to a narrow frame, stars and labels keep their on-screen size and the rows spread apart.

### Run Sky (signature)
- **Form:** one run as a radial star map. The question is the core, and each ring out from it is one level of the trace: stages, the agent's calls, the searches, then the passages each search returned. Time runs clockwise from twelve o'clock; the gap at the top names the stages' ring. Stars are the same channel colours as everywhere else (OIII vector, H-alpha graph, SII keyword, starlight for joining and judging). Gas sits behind every star that worked, and a dotted thread joins the same passage where two searches in one call both found it.
- **Behaviour:** pan by dragging, zoom with the wheel, pinch or the controls, and fit with 0. Selecting a star flies the camera to it and opens its detail; a passage's detail lists the other searches that found it. Folding a star pulls its children back into it with a "+N"; opening grows them out again. A live run ignites ring by ring: a working star carries diffraction spikes and its filament a travelling dash. The replay strip under the sky scrubs the same run. Stars and names keep their on-screen size at any zoom, and deeper names appear as you come closer.

### Developing Text (signature)
- **Behaviour:** a streamed draft sits at 78% opacity and brightens to 100% over 280ms when the final event confirms it. A rewrite develops in fresh (from 25% opacity and a 3px blur). A withdrawn draft collapses with a blur over 700ms, and nothing withdrawn is saved.

## Do's and Don'ts

### Do:
- **Do** tie OIII teal, H-alpha amber and SII rose to the vector, graph and keyword searches, and use starlight for fused results and primary actions.
- **Do** run `validate_palette.js` against both surfaces before changing any of the three channel values.
- **Do** keep text in ink (strong, body, muted), with a coloured dot carrying a series' identity.
- **Do** use the strong ease-out (`cubic-bezier(0.23, 1, 0.32, 1)`) for entrances, the drawer curve (`cubic-bezier(0.32, 0.72, 0, 1)`) for side panels, and make exits leave the way they came in.
- **Do** animate only transform and opacity, and under reduced motion swap movement for a fade rather than removing feedback.
- **Do** say severity in words ("Close to the limit.", "Limit reached.") next to the colour.

### Don't:
- **Don't** use an emission colour for decoration, headings, buttons or badges.
- **Don't** add glass, backdrop blur or glowing borders to plates.
- **Don't** animate per token; tokens are batched once per animation frame and the text simply grows.
- **Don't** set labels in tracked capitals, or use mono for anything but literal machine text.
- **Don't** name a CSS class after a Tailwind utility (`fixed`, `static`, `hidden`): the draft states are `ink-developing` and `ink-fixed` for that reason.
