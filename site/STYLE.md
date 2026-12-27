# ViTools visual system (`site/STYLE.md`)

**Direction A · Option 3: Vioxniv Personal Sister-Kit (Dual-Theme Parity).**

Personal repositories under `Vioxniv/*` combine the live `https://vioxniv.com` identity (`Familjen Grotesk`, Nocturne / Editorial Daylight surfaces, personal cat-ear `V` monogram) with the open-source editorial discipline of `Vidoxlabs/videsign` (`brand/repo-banners/banners-spec.md`: flat geometric craft, uniform-stroke monoline glyphs, VWXYZ five-bar signature stripe seated on a `#121214` chip in light mode, zero glow or 3D chrome).

## Order of authority

1. Task specification and contributor rules (`AGENTS.md`, `docs/decisions.md`).
2. Live `https://vioxniv.com` identity, tokens, and components (`public/css/tokens.css`, `DESIGN.md`, `public/favicon.svg`).
3. Public `Vidoxlabs/videsign` design system and banner discipline (`DESIGN.md`, `brand/README.md`, `brand/repo-banners/banners-spec.md`).
4. Taste.

## Brand identity and signature stripe

- **Mark:** Personal Vioxniv Nocturne cat-ear `V` monogram (`#11121a` tile, `#8b5cf6` rim, `#a78bfa` ears, `#f4f4f8` `V`). Do not redraw, approximate, or substitute Vidoxlabs Mark C on `Vioxniv/*` personal repositories.
- **VWXYZ five-bar signature stripe** (left to right, official order, `28×5` pills, `rx="2.5"`, `3px` gap, `152px` total width):
  - Violet `#8B5CF6`
  - Wisteria `#B4A7F2`
  - Xylia `#D92B3A`
  - Yarrow `#F0A020`
  - Zinnia `#E13D9E`
- **Contrast rules:**
  - **Light-mode chip:** Wisteria (`#B4A7F2`) and Yarrow (`#F0A020`) are ~2.01:1 on light surfaces (below the 3:1 WCAG 1.4.11 non-text floor). On every light surface, seat the five-bar stripe inside a `#121214` pill chip (`x="-8" y="-6" width="168" height="17" rx="4"`).
  - **Violet text rule:** White on `#8B5CF6` is 4.23:1 (fails normal text). Never set normal-size text on `#8B5CF6`.
  - **Xylia rule:** Never set `#D92B3A` as text and never use it alone; it appears only as one bar of the five-bar stripe.
  - **Neutral mixing rule:** On web CSS, use `color-mix(in oklab, ...)` rather than `in oklch` when mixing low-chroma neutrals to avoid powerless-hue tinting in Chromium.

## Tokens (Nocturne dark and Editorial Daylight light)

### Dark theme (`Nocturne`, default)

| Role | Token / source | Hex | Use |
| :-- | :-- | :-- | :-- |
| Banner field | `brand-field-dark` | `#121214` | GitHub README dark banner (`1280×320`) |
| Recessed surface | `--bg-recessed` | `#05060B` | Recessed bands and code frames |
| Primary canvas | `--bg-primary` | `#080A10` | Cover, spot, and diagram outer canvas |
| Elevated plate | `--bg-elevated` | `#10121A` | Rounded plates and cards |
| Floating surface | `--bg-floating` | `#181A23` | Solid motif blocks inside plates |
| Primary ink | `--text-primary` | `#F2F3F8` | Titles, glyphs (`#F7F7F5` on banner), headings (>16:1) |
| Secondary ink | `--text-secondary` | `#AEB1BA` | Taglines and mono sub-labels (>8.5:1 on `#10121A`) |
| Control / line border | `--border-control` | `#656876` | Meaningful diagram borders and connectors (>= 3:1) |
| Accent rule | `--accent-brand` | `#7F49EC` | Flat surgical seam or top rule (never a glow) |
| Accent text | `--accent-text` | `#BCA2FF` | Text accent labels on dark surfaces |

### Light theme (`Editorial Daylight`)

| Role | Token / source | Hex | Use |
| :-- | :-- | :-- | :-- |
| Banner field | `brand-field-light` | `#F7F7F5` | GitHub README light banner (`1280×320`) |
| Recessed surface | `--bg-recessed` | `#EAEBF1` | Recessed bands and code frames |
| Primary canvas | `--bg-primary` | `#F3F4F9` | Cover, spot, and diagram outer canvas |
| Elevated plate | `--bg-elevated` | `#FFFFFF` | Rounded plates and cards |
| Primary ink | `--text-primary` | `#10121B` | Titles, glyphs (`#121214` on banner), headings (>17:1) |
| Secondary ink | `--text-secondary` | `#41434E` | Taglines and mono sub-labels (>9.5:1 on `#FFFFFF`) |
| Control / line border | `--border-control` | `#7D808B` | Meaningful diagram borders and connectors (>= 3:1) |
| Accent rule | `--accent-brand` | `#6519CE` | Flat surgical seam or top rule (never a glow) |
| Accent text | `--accent-text` | `#5F11C4` | Text accent labels on light surfaces |

### Typography

- **Sans:** `"Familjen Grotesk", system-ui, -apple-system, "Segoe UI", sans-serif` (body weight `430`, strong `590`, title `680`, heading tracking `-0.015em` to `-0.02em`, sentence case).
- **Mono:** `ui-monospace, "SF Mono", SFMono-Regular, Menlo, Consolas, monospace` (only real code names, slugs, flags, identifiers).

## Dual-theme parity and accessibility rules

- **Zero layout shift:** Every dark/light pair shares byte-identical `viewBox`, `width`, `height`, coordinates, font sizes, and glyph placement. Only fills, strokes, and the light-mode `#121214` five-bar chip differ.
- **No generic AI chrome:** No glow, gradients, 3D renders, smoked glass, drop shadows, dot-grid or noise textures, `01`/`02`/`03` counter numbers, all-caps eyebrow labels, or glowing highlighted step cards.
- **Contrast floors:** Text `>= 4.5:1` (WCAG 1.4.3); meaningful UI borders, diagram boxes, and arrows `>= 3:1` (WCAG 1.4.11). Never rely on `#23252D` alone for meaningful boundaries.
- **Forced Colors Mode:** Every SVG includes `@media (forced-colors: active)` mapping surfaces to `Canvas`, inks/strokes/glyphs to `CanvasText`, and surgical accent rules to `Highlight`.
- **Clean standalone SVGs:** Explicit `viewBox`, `width`, `height`, `role="img"`, `aria-labelledby`, non-empty `<title>` and `<desc>`, zero `<script>`, zero inline `on*=` event handlers, zero external URLs or font fetches.

## Picture-type decision table

| The reader needs | Use | Made by |
| :-- | :-- | :-- |
| Repo identity and at-a-glance summary | Dual-theme README banner (`1280×320` SVG pair) | Hand-constructed SVG |
| Visual framing for a tool or overview guide | Dual-theme cover (`1280×720` 16:9 SVG pair) | Hand-constructed flat geometric SVG |
| Small iconographic concept marker | Dual-theme spot glyph (`512×512` 1:1 SVG pair) | Hand-constructed 64u monoline SVG |
| Flow, order, or architecture | Dual-theme diagram (`1120×340` SVG pair) | Hand-constructed SVG with real text |
| What it looks like in use | Real terminal output or screenshot | Captured from a real run |
| Exact options, limits, and errors | HTML or Markdown table | Generated from repository data |

## Asset specifications

| Asset | Dimensions | Grid / geometry rules |
| :-- | :-- | :-- |
| README banner (`banner-{dark,light}.svg`) | `1280×320` (4:1) | `80px` side margin; Vioxniv mark (`62px`), title (`60px`), tagline (`22px`, no terminal period), five-bar stripe; `190px` monoline glyph on the right. |
| Tool cover (`cover-{dark,light}.svg`) | `1280×720` (16:9) | Outer canvas + rounded plate (`rx="18"`, `1.5px` `--border-control` stroke); left editorial block (`56px` mark, `64px` title, `25px` two-line tagline, five-bar); right flat geometric motif with one surgical `#7F49EC`/`#6519CE` rule. |
| Spot glyph (`spot-*-{dark,light}.svg`) | `512×512` (1:1) | `64×64` unit grid with `6u` inset, uniform stroke `1.6u` (`1/40` of square), round caps and joins, single ink (`#F2F3F8` dark / `#10121B` light), rendered at `256px` with label below. |
| Pipeline diagram (`how-it-works-{dark,light}.svg`) | `1120×340` | Four equal-width horizontal stage cards (`228×166`, `36px` gap, `>= 3:1` borders and arrows), flat violet top accent rule on the primary stage (`Compile` for ViTools, `Captions first` for `yt-md`), single-row chip strip below. |
| Social card (`social-dark.png`) | `1200×630` | Composed dark Nocturne OpenGraph PNG rendered from standalone SVG with zero metadata chunks (`< 100 KB`): Vioxniv mark, real `Familjen Grotesk` title and tagline, VWXYZ five-bar stripe, and flat tool motif. |
| Plugin / package icon (`logo.png`) | `512×512` (1:1 RGBA PNG) | Opaque Nocturne `#10121A` plate with subtle `#656876` rounded frame (`rx="44"`, inset `24px`) and crisp flat tool/brand motif (`brand_color = "#7F49EC"`), zero text, zero glow, `< 100 KB`, zero metadata chunks. |
| Antigravity icon (`logo-antigravity.png`) | `512×512` (1:1 RGBA PNG) | Same flat Nocturne emblem inside a `412×412` rounded tile (`rx="72"`, `#7F49EC` rim) centered over a `50px` (~10%) fully transparent margin (`rgba(0,0,0,0)`). |

### Dual-theme HTML / README embedding

Use `<picture>` with `prefers-color-scheme: dark` and set explicit `width` and `height` to prevent layout shift. On `vioxniv.com`, set `fetchpriority="high"` (and never `loading="lazy"`) on the single hero/LCP visual above the fold, and `loading="lazy"` on below-the-fold visuals.

```html
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="site/visuals/vitools/banner-dark.svg">
  <img src="site/visuals/vitools/banner-light.svg" alt="ViTools banner: ..." width="1280" height="320">
</picture>
```

## Manifest and packaging isolation

- `site/visuals/manifest.json` records every file under `site/visuals/` with `path`, `tool`, `type` (`banner`, `cover`, `spot`, `diagram`, `screenshot`, `social`), `theme` (`dark`, `light`, `adaptive`), `alt`, `sha256`, `size_bytes`, `width`, `height`, `date`, and `how_made`.
- Nothing under `site/` may enter built wheels (`packages/*/pyproject.toml`) or generated plugins (`plugins/**`).
- `vitools site export` enforces manifest coverage, non-empty `alt` text, exact SHA-256/size checks, SVG `<title>`/`<desc>`/no-script/no-external-ref checks, zero symlinks, and strict privacy scans.

## Design evolution

1. **M1 initial pass (superseded):** Explored four generated dark-studio 3D still-life renders ("night museum exhibit"; 4 images generated via the built-in image tool, model `not shown`, 0 rejected) plus a numbered pipeline SVG.
2. **Brandkit alignment review:** Auditing against `Vidoxlabs/videsign` (`banners-spec.md`), `vioxniv.com`, and Modern Web Guidance flagged the mismatch between 3D glowing renders and the flat geometric brandkits, plus `01–04` counters, eyebrows, and `< 3:1` hairlines in the diagram.
3. **Direction A · Option 3 locked in (current):** Explored three side-by-side 1440 px boards in Stitch (`projects/17941561038145128663`) and implemented **Option 3 — Dual-Theme Parity Board** as 12 crisp standalone production SVGs (dark + light pairs, 1.9–6.8 KB each, zero AI raster renders shipped).
