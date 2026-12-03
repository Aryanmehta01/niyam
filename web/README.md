# Niyam web

The frontend for Niyam (नियम, "rule"): a question-answering system over Reserve Bank of India
regulations that cites its sources, verifies every citation, and publishes its own evaluation.
Product and API contract: [`../SPEC.md`](../SPEC.md). Design direction: [`DESIGN.md`](DESIGN.md).

Next.js 16 (App Router), React 19, TypeScript in strict mode, CSS Modules. One runtime dependency
beyond the framework: GSAP, for the retrieval figure. No UI library, no chart library, no icon set.

## Run it

```bash
npm ci
cp .env.example .env.local     # optional: point NEXT_PUBLIC_API_BASE at the API
npm run dev                    # http://localhost:3000
```

| script | what it does |
|---|---|
| `npm run dev` | development server on port 3000 |
| `npm run build` | production build (standalone output) |
| `npm start` | serve the production build |
| `npm run lint` | ESLint, zero warnings allowed |
| `npm run typecheck` | `next typegen`, then `tsc --noEmit` |
| `npm run samples` | regenerate the placeholder fixtures in `public/samples/` |

`NEXT_PUBLIC_API_BASE` (default `http://localhost:8000`) is the API as the browser sees it. It is
inlined at build time, so changing it means rebuilding.

## Routes

| route | what is on it |
|---|---|
| `/` | The mark, a question box that hands off to `/ask`, the before/after numbers read from `/api/evals/latest`, a short "how it works". |
| `/ask?q=&config=` | The workspace. The URL holds the question and the retrieval configuration, so an answer can be linked to. |
| `/evals?run=` | The ablation: before/after, slope chart with confidence intervals, per-question matrix and drill-down, abstention and latency. |
| `/corpus` | What is indexed, from `/api/corpus/stats` and `/api/documents`. |
| `/how` | The architecture as a diagram, and the limitations. |

## Live API or sample data

On load the app makes one request to `GET /api/health` (2.5 s timeout).

- If it answers, every page uses the live API.
- If it does not, the app enters **sample-data mode**: a banner says so on every page, the header
  status reads "Sample data", and everything is replayed from `public/samples/`. Figures drawn
  from fixtures are overprinted SPECIMEN. `/ask` can only replay the recorded questions and says
  so if you type a different one.
- `?sample=1` on any URL forces sample-data mode while the API is up.

### The fixtures are placeholders

Everything in `public/samples/` today is written by `scripts/make-samples.mjs`. It is invented
specimen text ("[Specimen text, not RBI wording.]") and invented numbers, in the exact shapes of
the contract, so the interface can be built and reviewed before the backend exists. Each file
carries `"_placeholder": true`, and the eval run carries `"fake": true`. **None of it is a
result.** Replace it with recordings of real responses once the backend runs:

| file | source |
|---|---|
| `health.json` | `GET /api/health` |
| `corpus_stats.json` | `GET /api/corpus/stats` |
| `documents.json` | `GET /api/documents` (`{total, items}`; filtered and paged in the browser) |
| `documents/<id>.json` | `GET /api/documents/{id}` |
| `chunks/<id>.json` | `GET /api/chunks/{id}`, one per chunk that a recorded answer cites or retrieves |
| `evals/runs.json`, `evals/latest.json`, `evals/runs/<id>.json` | `GET /api/evals/runs`, `/latest`, `/runs/{id}` |
| `ask/index.json` | `{questions: [{slug, question, configs}]}`: what can be replayed |
| `ask/<slug>.<config>.json` | `{question, config, events: [{t_ms, event, data}]}`: the SSE events of one `POST /api/ask`, each with its offset from the start of the request |

Real recordings should drop the `_placeholder` key; the banner then describes them as recordings
of real responses instead of placeholders.

## How the code is laid out

```
src/app/                 routes; pages are server components that render one client view
src/lib/api/types.ts     wire types, by hand from SPEC §6 and evals/README.md
src/lib/api/client.ts    live and sample implementations of one Api interface
src/lib/api/sse.ts       text/event-stream reader over fetch + ReadableStream (POST, abortable)
src/lib/api/normalise.ts loose wire JSON -> strict shapes (metrics with intervals, corpus stats)
src/lib/api/context.tsx  ApiProvider (live or sample), useApi, useResource
src/components/system/   Plate, Rule, Folio, Seal, Glyph, RollingNumber, Specimen
src/components/guilloche the generative guilloche engine and its canvas host
src/components/ask/      workspace, retrieval race, answer, citation thread, source viewer
src/components/{landing,evals,corpus,how}/
```

Things worth knowing before changing them:

- **The guilloche is state, not decoration.** `engine.ts` deals each band's strands into two
  interleaved sets. `retrieving` counter-rotates them (BM25 against dense), `fused` phase-locks
  them, `settled` stops them and strikes the seal, `abstained` stops them still apart. The spec is
  seeded from a hash of the question, so a question always draws the same figure. The loop runs
  only while the canvas is on screen and moving, and the device pixel ratio is capped at 2.
- **The race is paced, the answer is not.** Retrieval stages can arrive milliseconds apart, so
  `useReveal` releases them to the figure one at a time. Answer tokens are shown the moment they
  arrive.
- **Streamed text is a draft.** `token` events precede server-side citation verification, so the
  stream is rendered as a labelled, unverified draft and replaced by `answer_markdown` on `final`.
  If `final` is an abstention the draft is removed.
- **Answers are never injected as HTML.** `markdown.tsx` is a small renderer that only produces
  React elements.
- **Colour.** Every colour is one of the custom properties at the top of `globals.css`, or a
  `color-mix` of two of them.
- **Motion.** `prefers-reduced-motion` gives final states: CSS animation and transition durations
  are zeroed globally, the canvas draws its resting frame, and JavaScript animation is skipped.

## Deploying

`Dockerfile` builds the standalone server (`node server.js`, port 3000, non-root user 1001):

```bash
docker build --build-arg NEXT_PUBLIC_API_BASE=https://api.example.org -t niyam-web .
docker run -p 3000:3000 niyam-web
```

On Vercel, set the project root to `web/` and `NEXT_PUBLIC_API_BASE` in the project settings; no
other configuration is needed. The API must list the site's origin in `CORS_ORIGINS`, because
the browser calls it directly.

`NIYAM_DIST_DIR` (optional, local only) moves the build output, for a checkout inside an
iCloud-synced folder where `.next` should be `.next.nosync`. Leave it unset in Docker and CI.

## Known gaps

- Fonts are fetched from Google Fonts by `next/font` at build time, so the build needs network access.
- `/api/corpus/stats` is read with the keys the live API sends (`documents_by_type`, `documents_by_year`,
  `documents_by_department`, `token_histogram`, `issued_range`, `last_fetched_at`, `coverage_gaps`,
  `crawl.excluded_by_reason`). Older spellings are still accepted; the placeholder fixture uses them.
- Chunk text is rendered by `components/system/Passage.tsx`: pipe tables become real tables that scroll
  sideways, `[^n]` becomes a footnote mark, `[image not reproduced]` becomes a labelled placeholder.
  Checked against the live corpus on 3 Dec 2026; other markdown in chunk text is shown as written.
- `/ask` has an "Applies to" filter fed by `GET /api/entities` (URL state `?entity=`), sent as `filters.entity`.
  It is hidden in sample-data mode. Superseded documents are tagged in the corpus list and the source viewer;
  there is no switch for `include_superseded` yet.
- Sample-data mode cannot run `POST /api/search`; nothing in the interface depends on it.
