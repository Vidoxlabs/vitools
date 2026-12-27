# ViTools visual system (`site/STYLE.md`)

Working name: **night museum exhibit**. Every generated picture shows one physical object on display in a dark, quiet room.

## Order of authority

1. Task specification and contributor rules (`AGENTS.md`, `docs/decisions.md`).
2. Live website code, tokens, and components at `https://vioxniv.com` (`public/css/tokens.css`, `DESIGN.md`).
3. Public ViDesign rules in `Vidoxlabs/videsign` (`DESIGN.md`).
4. Taste.

Where (2) and (3) disagree, the live site wins for web UI and diagrams.

## Live site tokens and ViDesign reconciliation

Exact values read from `https://vioxniv.com` (`public/css/tokens.css`, checked 2026-12-27). Hex equivalents are converted from sRGB-gamut OKLCH.

### Dark theme (`Nocturne`, default)

| Token | Value | sRGB hex | Use |
| :-- | :-- | :-- | :-- |
| `--bg-recessed` | `oklch(0.125 0.012 275)` | `#05060B` | Recessed bands and code frames |
| `--bg-primary` | `oklch(0.145 0.014 275)` | `#080A10` | Page canvas |
| `--bg-elevated` | `oklch(0.185 0.016 275)` | `#10121A` | Elevated cards and diagram boxes |
| `--bg-floating` | `oklch(0.220 0.018 275)` | `#181A23` | Popovers and hover states |
| `--text-primary` | `oklch(0.965 0.006 275)` | `#F2F3F8` | Headings and primary body copy |
| `--text-secondary` | `oklch(0.760 0.014 275)` | `#AEB1BA` | Supporting prose and captions |
| `--text-muted` | `oklch(0.640 0.014 275)` | `#898C95` | Subtle metadata and labels |
| `--border-subtle` | `oklch(0.265 0.016 275)` | `#23252D` | Dividers and bordered figure frames |
| `--border-strong` | `oklch(0.355 0.022 275)` | `#383B48` | Emphasized outlines and arrows |
| `--accent-brand` | `oklch(0.560 0.230 292.7)` | `#7F49EC` | Primary buttons and key accents |
| `--accent-focus` | `oklch(0.660 0.220 292.7)` | `#9B6EFF` | Focus rings and active diagram step |
| `--accent-text` | `oklch(0.780 0.160 292.7)` | `#BCA2FF` | Accent labels on dark surfaces |
| `--state-asks` | `oklch(0.815 0.145 78)` | `#F6B645` | "Needs approval / partial" status |
| `--state-runs` | `oklch(0.790 0.155 162)` | `#3FD99C` | "Tested / passing" status |

### Light theme (`Editorial Daylight`, `[data-theme="light"]`)

| Token | Value | sRGB hex | Use |
| :-- | :-- | :-- | :-- |
| `--bg-recessed` | `oklch(0.942 0.008 275)` | `#EAEBF1` | Recessed bands and code frames |
| `--bg-primary` | `oklch(0.968 0.006 275)` | `#F3F4F9` | Page canvas |
| `--bg-elevated` | `oklch(1.000 0 0)` | `#FFFFFF` | Elevated cards and diagram boxes |
| `--bg-floating` | `oklch(0.928 0.009 275)` | `#E5E7ED` | Popovers and hover states |
| `--text-primary` | `oklch(0.185 0.018 275)` | `#10121B` | Headings and primary body copy |
| `--text-secondary` | `oklch(0.385 0.018 275)` | `#41434E` | Supporting prose and captions |
| `--text-muted` | `oklch(0.480 0.016 275)` | `#5B5D67` | Subtle metadata and labels |
| `--border-subtle` | `oklch(0.865 0.010 275)` | `#D0D2D9` | Dividers and bordered figure frames |
| `--border-strong` | `oklch(0.755 0.016 275)` | `#ACAFBA` | Emphasized outlines and arrows |
| `--accent-brand` | `oklch(0.460 0.240 292.7)` | `#6519CE` | Primary buttons and key accents |
| `--accent-text` | `oklch(0.440 0.235 292.7)` | `#5F11C4` | Accent labels on light surfaces |
| `--state-asks` | `oklch(0.440 0.120 68)` | `#7C4200` | "Needs approval / partial" status |
| `--state-runs` | `oklch(0.400 0.120 162)` | `#005A33` | "Tested / passing" status |

### Typography, radii, and shadows

- Sans font: `"Familjen Grotesk", system-ui, -apple-system, "Segoe UI", sans-serif` (body weight `430`, strong `590`, title `680`, heading tracking `-0.015em`, sentence case).
- Mono font: `ui-monospace, "SF Mono", SFMono-Regular, Menlo, Consolas, monospace` (commands, slugs, flags, small identifiers).
- Radii: `--radius-sm: 0.375rem` (6 px), `--radius-md: 0.625rem` (10 px), `--radius-pill: 999rem`.
- Figure shadow: `--shadow-cover` (`0 1px 0 oklch(1 0 0 / 0.04) inset, 0 18px 40px oklch(0 0 0 / 0.45)` on dark; softer cool shadow on light).

### Conflicts between live site and ViDesign (`Vidoxlabs/videsign/DESIGN.md`)

| Area | Live site (`vioxniv.com`) | ViDesign (`DESIGN.md`) | Resolution |
| :-- | :-- | :-- | :-- |
| Font family | `Familjen Grotesk` + system monospace | `Geist` + `Geist Mono` | **Live site wins** for web pages and SVG diagrams. |
| Surface tokens | OKLCH hue 275 (`#080A10`/`#10121A` dark; `#F3F4F9`/`#FFFFFF` light) | Legacy hex (`#0A0A0E`/`#12121A`/`#1C1C24` dark; `#F8F9FA` light) and ADR-027/029 chroma ramp | **Live site wins** for web pages and SVG diagrams. Generated exhibit prompts keep `#0A0A0E` fading to `#12121A`, which sits cleanly inside the live site's dark bordered figure frames. |
| Violet accent steps | OKLCH hue 292.7 (`#7F49EC`/`#743ADE` dark; `#6519CE` light) | `#8B5CF6` / `#6D28D9` / `#5B21B6` | **Live site wins** for UI and SVG tokens. Generated exhibit prompts specify `#8B5CF6` as the violet light accent (same hue family `292.7`). |
| Card framing | Borderless stepped tonal cards for prose; dark bordered rounded frames (`--radius-md`, `--border-subtle`, `--shadow-cover`) for dark visuals | Mixed thin-border cards | Use borderless stepped tonal surfaces for prose and dark bordered rounded frames for generated visuals in **both** themes. |
| Generated image rules | None | None | Defined in this document (`site/STYLE.md`). |

## Picture-type decision table

Choose the asset type by what the reader must learn. This rule overrides style.

| The reader needs | Use | Made by |
| :-- | :-- | :-- |
| A feeling for what the tool is | Cover or small spot picture | Built-in image tool |
| How data moves, what happens in which order, what connects to what | Diagram | Hand-written SVG with real text |
| What it looks like in use | Real terminal output or real screenshot captured from a run | The tool itself |
| Exact options, limits, and errors | HTML or Markdown table | Generated from repository data |

No generated picture may carry information that the reader needs, and no generated picture may imitate a terminal, an app, or a diagram. All labels are real text in HTML, Markdown, or SVG.

## The look: night museum exhibit

- **Background:** near-black `#0A0A0E` fading softly and evenly to `#12121A`. No scenery, grid, dots, stars, circuit boards, room reflections, or floating particles.
- **Subject:** one clear physical object or one simple arrangement representing what the tool does.
- **Materials:** matte charcoal graphite, dark smoked glass, and crisp pale warm-white paper.
- **Light:** one soft diffused key light from the upper left, plus one violet accent `#8B5CF6` marking the single part that matters. Violet covers no more than about 10% of the frame.
- **Camera:** three-quarter view from slightly above, fixed 50mm studio product focal length, sharp focus, subject filling roughly 60% of the frame with calm space around every edge.
- **Both themes:** use the exact same dark picture in both dark and light site themes, inside the site's bordered rounded figure frame (matching how product screenshots appear on `https://vioxniv.com`).
- **Never:** words, letters, numbers, typography, labels, symbols, fake interfaces, terminals, logos, brand marks, people, hands, robots, glowing brains, neon city scenes, lens flare, rainbow gradients, or new versions of existing mascot or companion characters.

## Fixed prompt template

Only `{SUBJECT}` and `{VIOLET_MARK}` change between pictures. Copy the rest verbatim.

```text
Minimal studio still-life photograph styled as a night museum exhibit in a dark, quiet room.
Background: solid near-black #0A0A0E fading softly and evenly to #12121A behind the object, completely empty with no scenery, grid, dots, stars, circuit boards, reflections of a room, or floating particles.
Subject: {SUBJECT}
Materials: matte charcoal graphite, dark smoked glass, and crisp pale warm-white paper.
Lighting: one soft diffused key light from the upper left casting gentle grounded shadows, plus a single restrained violet (#8B5CF6) accent glow covering no more than 10% of the frame that marks {VIOLET_MARK}.
Camera: three-quarter view from slightly above, fixed 50mm studio product focal length, sharp focus across the object, the object centered and filling about 60% of the frame with generous calm dark space around all edges.
Strictly forbidden: any words, letters, numbers, typography, labels, symbols, fake interfaces, terminals, logos, brand marks, people, hands, robots, glowing brains, neon cities, lens flare, or rainbow gradients.
```

## Anchors and reference reuse

1. Generate the four anchor pictures first: `vitools/cover.webp`, `yt-md/cover.webp`, `vitools/spot-sync.webp`, and `yt-md/spot-boundary.webp`.
2. Approve the two cover anchors first, then pass approved anchor file paths as reference images when generating the spot anchors and every later tool picture.
3. Compare candidates side by side on a single contact sheet against real dark and light site screenshots.

## File, diagram, and metadata rules

- **Generated raster files:** stored under `site/visuals/<tool>/` as WebP, `1600` px on the long side, at most `300,000` bytes (300 KB). Covers are `16:9` (`1600×900`). Spots are `1:1` (`1600×1600`).
- **Diagrams:** hand-written SVG under `site/visuals/<tool>/` with `<title>`, `<desc>`, real text, CSS custom properties (or `currentColor`) supporting both dark and light themes via `@media (prefers-color-scheme: light)` and `[data-theme="light"]`, zero `<script>` elements, zero inline event handlers, and zero external URLs or references. Keep labels readable at small widths; the website renders a stacked variant at `320` px wide instead of shrinking tiny text.
- **Social cards (`1200×630`):** composed by script from an approved cover plus real text. The image tool never draws text.
- **Manifest:** `site/visuals/manifest.json` lists every file with `path`, `tool`, `type`, `alt`, `sha256`, `size_bytes`, `width`, `height`, `date`, and `how_made`. Generated entries also record the full `prompt`, `references`, `model` (or `"not shown"`), `attempts`, and 7-criterion `scores`.
- **Metadata hygiene:** strip any personal or machine EXIF metadata (paths, usernames, hostnames, editor names). Do not strip provider AI watermarks or content credentials.
- **Packaging isolation:** nothing under `site/` may ever enter built wheels (`packages/*/pyproject.toml`) or generated plugins (`plugins/**`).

## Scoring rubric and QA checklist

Score every candidate from 1 to 5 on all seven criteria:

1. **Background** — smooth near-black `#0A0A0E` to `#12121A`, completely empty.
2. **Light** — one soft upper-left key light with gentle grounded shadow.
3. **Violet share** — restrained `#8B5CF6` accent marking the key feature, <= 10% of frame.
4. **Camera** — three-quarter view from slightly above, ~50mm feel, ~60% subject fill, calm margins.
5. **Material** — believable matte graphite, smoked glass, and pale paper.
6. **Subject clarity** — readable silhouette and clear metaphor for what the tool does.
7. **Absence of text** — zero letters, numbers, symbols, fake UI, warped shapes, extra objects, or brand lookalikes.

Rules:
- Any score below **4** triggers regeneration (at most 3 retries per picture; total budget < 60 generated images including rejects).
- If a picture still fails after 3 retries, use a diagram or omit the picture.
- Inspect every final WebP at **full size** and at **320 px wide**.

## Accepted and rejected examples

### Accepted M1 anchors (4 generated, 4 kept, 0 rejected; image model: `not shown`)

| File | Aspect | Size | Scores (Bg / Light / Violet / Cam / Mat / Clarity / No-text) | Why accepted |
| :-- | :-- | :-- | :-- | :-- |
| `vitools/cover.webp` | 16:9 (`1600×900`) | 43.8 KB | 5 / 5 / 5 / 5 / 5 / 5 / 5 | One matte block enters a dark press and exits as six distinct shapes on a pale runner; tiny violet seam marks the split; zero text. |
| `yt-md/cover.webp` | 16:9 (`1600×900`) | 35.6 KB | 5 / 5 / 5 / 4 / 5 / 5 / 5 | Continuous smoked-glass ribbon folds cleanly into crisp pale paper at a hairline violet crease; plinth sits slightly low (camera 4/5) but stays balanced at 320 px. |
| `vitools/spot-sync.webp` | 1:1 (`1600×1600`) | 87.2 KB | 5 / 5 / 5 / 5 / 5 / 5 / 5 | Generated with both cover anchors as references; eight distinct smoked-glass tabs fan cleanly from one graphite spine with restrained violet accent. |
| `yt-md/spot-boundary.webp` | 1:1 (`1600×1600`) | 81.0 KB | 5 / 5 / 5 / 5 / 5 / 5 / 5 | Generated with both cover anchors as references; crisp paper stack enclosed in a smoked-glass vitrine marked by a single top-edge violet hairline. |

### Rejection triggers (apply to every future candidate)

No M1 candidate required regeneration. Reject and regenerate any future candidate showing:

- **Stray glyphs or fake UI** (score < 4 on *absence of text*) — e.g. engraved letters on a plinth, terminal lines on paper, or logo-like silhouettes.
- **Over-lit violet wash** (score < 4 on *violet share*) — e.g. purple haze filling the background or exceeding ~10% of the frame.
- **Busy backdrop** (score < 4 on *background*) — e.g. visible room walls, grids, starfields, dust particles, or lens flare.
- **Drifting materials or camera** (score < 4 on *material* or *camera*) — e.g. chrome sci-fi objects, dramatic top-down/low-angle tilt, or tight crops touching frame edges.
