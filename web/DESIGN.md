# Niyam — design direction (frontend)

Read `../SPEC.md` first (product, API contract, §8 routes). This file is the creative brief. The bar is an award-level product site with real motion design, not a dashboard template. It must not look AI-generated.

## The idea: "engraved, then verified"
Central banks print trust. Banknotes, bonds and gazettes share a visual language: **guilloche** (the fine interlaced engraved line patterns on currency), rosettes, micro-text, serial numbers, intaglio borders, seals, ruled ledgers, numbered clauses. Niyam borrows that language for a system whose whole point is that answers are traceable to an official source. The machine side (retrieval, ranking, scores) is drawn with the precision of engraving; the proof side (citations) is drawn as fine threads that physically connect a sentence to the clause it came from.

Wordmark: **नियम** (Devanagari) alongside "Niyam". Use both; the Devanagari is the mark.

## Signature motion (build these properly; they are the product's identity)
1. **Living guilloche.** A generative guilloche engine (canvas 2D or SVG paths; hypotrochoid/epitrochoid and envelope-modulated sine bands, hairline strokes, 0.5–0.75px) used as the hero figure, section dividers, and loading states. It is not wallpaper: its parameters are **driven by real state**. Idle: slow phase drift. While retrieving: lobes spin up, bands split into two interleaved sets (BM25 and dense). On fusion: the two sets phase-lock into one rosette. On answer: it settles into a still, sharp seal. Parameters can be seeded from the query hash so each question has its own rosette, like a serial-numbered note.
2. **The retrieval race.** On `/ask`, the real `stage` SSE events render as a ranked-lanes figure: a BM25 column and a dense column of candidate slips arrive; slips for the same chunk are joined by a thread; they fuse into one column (reciprocal rank fusion shown as positions sliding, FLIP-animated); the reranker then visibly reorders them, with rank deltas (▲3, ▼5) and score bars. Chunks that end up in the context get stamped. Every slip is real data and is clickable. This figure is the product's explanation of itself; make it legible first, beautiful second.
3. **Citation threads.** In the answer, each `[n]` marker is a small serial-number chip. Hover or focus draws an engraved thread from the chip to the source slip, and the exact quoted span is underlined in the source viewer (the verified `quote`). Clicking pins it. Unverified claims never render; an abstention renders as a dignified "NOT FOUND IN THE INDEXED RECORD" plate with the nearest documents, not as an error.
4. **Evals as an instrument panel.** `/evals`: the before/after table is the headline (dense → hybrid → hybrid + reranker), animated as a slope chart whose lines draw between configurations with confidence-interval ticks; big numerals count to the real values; a per-question matrix (questions × configs, cell = rank of the gold passage) that you can sort and click into to see exactly what was retrieved and where the gold passage ranked. Failures are shown, not hidden.
5. **Type as motion.** Use a variable display face and animate its axes on section entrances and on state changes (e.g. the config name tightening when it becomes active). Numerals are tabular everywhere and roll like a counter.

## Visual system
- **Palette** (define as CSS custom properties; no other colours):
  - `--paper #F3F1EA` (banknote paper, slightly cool ivory), `--paper-2 #E9E6DC`, `--paper-3 #DAD6C8`
  - `--ink #0E1A2B` (intaglio blue-black), `--ink-2 #3A4658`, `--ink-3 #7C8696`
  - `--engrave #1F3A5F` (the guilloche line colour, deep banknote blue)
  - `--seal #B3261E` (vermilion seal: the one hot accent; used for the active state, the stamp, rank-up deltas)
  - `--verify #1C6B4A` (banknote green: verified/passing only)
  - `--gold #A6812F` (sparingly: gold-passage markers in evals, serial numbers)
  - dark surface for the eval instrument panel and code: `--night #0B1320`, `--night-ink #E8E4D8`
- **Type** (Google Fonts, self-hosted through `next/font`): display/UI **"Schibsted Grotesk"** (variable weight) for interface and headlines; reading **"Source Serif 4"** (variable, optical size) for answers and document text, since regulations are read, not skimmed; data **"IBM Plex Mono"** for scores, ids, serials; Devanagari **"Tiro Devanagari Hindi"** for the wordmark. If a face is unavailable in `next/font/google`, pick the closest serious alternative and say so.
- **Geometry**: square corners; hairline rules (1px, and 0.5px where the device allows); double-rule borders and corner ornaments drawn in SVG for "plate" elements; ledger grids. No drop shadows, no glassmorphism, no gradients except the engraved line density itself, no glow, no emoji, no stock icon set (draw the few glyphs needed), no rounded cards, no purple.
- **Layout**: editorial 12-column, asymmetric, generous scale contrast (huge numerals next to 11px mono micro-text). Micro-text lines (like banknote microprinting) may carry real metadata: corpus size, index build time, model ids.
- **Tone of copy**: precise, plain, a little dry. It reads like an engineer wrote it. No "AI-powered", "seamless", "unlock", "supercharge". State limits honestly (this is not legal advice; the corpus has a cut-off date; here is what it gets wrong).

## Engineering requirements
- Next.js (App Router) + TypeScript strict, React Server Components where natural; client components for the interactive figures. Styling with CSS Modules or vanilla-extract-free plain CSS + custom properties (no Tailwind default look, no component library). Animation: GSAP (ScrollTrigger, Flip, DrawSVG are free) and/or Motion; canvas for the guilloche. Lenis for scroll if it earns its keep.
- Data layer: a typed API client generated by hand from SPEC §6 types; SSE consumption via `fetch` + `ReadableStream` (POST), with abort on new question; URL-addressable state (`/ask?q=...&config=...`) so answers are shareable.
- **Sample-data mode**: if the API is unreachable, the app says so in a visible banner and replays recorded real responses from `public/samples/` (the manager will supply real recordings once the backend runs; until then build against hand-written fixtures in the exact contract shape, clearly marked as placeholders).
- Responsive from 360px to 2560px, with a deliberate tablet layout; touch equivalents for every hover interaction. `prefers-reduced-motion` gives the final states without choreography. Keyboard accessible throughout, visible focus, AA contrast, semantic landmarks, `aria-live` for streamed answers.
- Performance budget: LCP < 2.0s on a mid laptop, no layout shift from fonts, canvas loops paused off-screen and capped at DPR 2, route-level code splitting for the heavy figures.
- Quality gates: `npm run build`, `npm run lint`, `npm run typecheck` all clean. A `Dockerfile` (standalone output) for deployment and compatibility with Vercel.
