# Passersby identity system

One route, one mark: a lowercase **p** built on a 96 px grid. The stem and bowl make the letter; the orange trace is the pass; the dot is the finding at the end.

The identity is deliberately plain-spoken. It should feel at home in a terminal, a GitHub repository, and a test report, not like a startup badge.

## Start here

- [Passersby_Brand_Guide.pdf](Passersby_Brand_Guide.pdf) — 12-page identity guide, 16:9, print-ready.
- [Passersby_Brand_Board.png](Passersby_Brand_Board.png) — one-page 1800 × 2600 summary.
- [logos/](logos/) — SVG masters and raster exports.
- [tokens/](tokens/) — the palette and type scale as CSS and JSON.

## The mark

The master is a 96 px grid: a 10 px ink stem and bowl, a 4 px Signal trace, and a 5.2 px Signal finding dot. The trace starts at the baseline, follows the outside of the bowl, and ends at the dot. Keep that order. Do not separate the dot from the trace or close the gap between the trace and the bowl.

The full mark tells the story. The compact mark keeps the silhouette when the full trace would disappear.

## File index

| Folder | What is there | Use it for |
| --- | --- | --- |
| `logos/` | Primary, stacked, wordmark, mark, compact mark, app icon, favicon, animated SVG, and reverse/monochrome variants | Production. SVG is the master. |
| `logos/png/` | 16–1600 px raster exports | Platforms that cannot take SVG. |
| `patterns/` | Dot field, field grid, and trail patterns | Backgrounds and report dividers. |
| `social/` | GitHub 1280 × 640, banner 1500 × 500, avatar 1024 (PNG) | Repository and profile surfaces. |
| `templates/` | Report cover 1200 × 1600, README header 1280 × 320 (PNG) | Specimen applications. |
| `tokens/` | `brand-tokens.css`, `brand-tokens.json` | Implementation. |

The logo SVGs are outlined. They do not need Franklin Gothic installed.

## Clear space and minimum size

**Clear space:** keep one bowl diameter (1X) of empty space on every side of a lockup. On busy photography, place the lockup on a solid Paper or Ink panel instead of adding an outline.

| Lockup | Minimum width | Notes |
| --- | --- | --- |
| Primary horizontal | 120 px / 30 mm | Below this, switch to the stacked lockup or the mark. |
| Stacked | 80 px / 20 mm | Use in square or narrow spaces. |
| Mark | 32 px / 8 mm | Full trace. |
| Compact mark | 16–40 px / 4–10 mm | Favicon, app chrome, small UI. |

Below 40 px, use the compact mark. Do not squeeze the primary lockup into a favicon.

## Colour

| Token | Hex | Job |
| --- | --- | --- |
| Ink | `#151914` | Primary text and the mark on Paper. |
| Paper | `#F4F0E6` | Primary ground. |
| Paper 2 | `#FBF8F0` | Cards and raised surfaces. |
| Signal | `#FF5A36` | The trace, the finding dot, severity, selected states. |
| Field | `#B9C4B2` | Quiet support and secondary labels. |
| Graphite | `#4A4F47` | Secondary text. |
| Line | `#D8D2C4` | Rules and borders on Paper. |

Signal is an accent, not body text. Signal on Paper is 2.7:1; use Ink for copy and reserve Signal for marks, rules, tags, and evidence. Ink on Paper and Paper on Ink are both 15.6:1. Signal on Ink is 5.7:1.

## Type

| Role | Face | Open fallback |
| --- | --- | --- |
| Display and wordmark | Franklin Gothic Medium | Libre Franklin |
| Technical labels, run IDs, logs | Cascadia Mono | IBM Plex Mono |
| Body and reports | Segoe UI | Inter |

The wordmark is outlined; the logo files do not depend on any font. The type specimens use system fonts. Those fonts are not distributed with this kit; their licences stay with their owners. If you substitute an open fallback, expect small metric differences and retest any lockup you rebuild.

## Motion

The logo draws in the order the route is walked:

- **0–600 ms:** stem and bowl draw together.
- **600–900 ms:** the orange trace follows the bowl.
- **900 ms:** the dot lands.
- **Last:** the wordmark fades in.

Use a 900 ms ease-out. No bounce, no spin, no glow. The animated master is `logos/passersby-logo-animation.svg`.

## Rules

1. Use the supplied SVG files. Do not rebuild the lockup or retype the wordmark.
2. Do not stretch, squash, rotate, outline, or add shadows and glows.
3. Do not change the gap between the mark and the wordmark.
4. Do not recolour the trace or dot outside the approved palette.
5. Do not use Signal for body copy.
6. Keep the mark, trace, and dot in the same relationship at every size.

## Source

The project is public at [github.com/Mohdjey123/passersby](https://github.com/Mohdjey123/passersby).

Version 1.0 / December 2026.
