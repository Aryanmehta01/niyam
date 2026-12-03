# niyam.ingest: RBI regulations into Postgres + BM25

```
cd backend
uv run python -m niyam.ingest all [--limit N] [--prune]      # crawl -> parse -> chunk -> embed -> load -> versions -> index -> stats
uv run python -m niyam.ingest crawl [--limit N] [--include-amendments] [--include-notices] [--since 2023]
                                    [--refresh-listings] [--enumerate-only]
uv run python -m niyam.ingest parse|chunk [--limit N] [--force]
uv run python -m niyam.ingest embed [--limit N] [--batch-size 32]
uv run python -m niyam.ingest load [--limit N] [--prune]
uv run python -m niyam.ingest versions                        # superseded documents (metadata only)
uv run python -m niyam.ingest index [--force]
uv run python -m niyam.ingest stats
```

Every stage is resumable and idempotent: it skips a document whose inputs and code version are
unchanged (`PARSER_VERSION`, `CHUNKER_VERSION`, the embedding model), so re-running `all` changes
nothing in the database, the index or `corpus_stats.json`. `--limit N` takes the same stratified
sample (round-robin over document types) in every stage, which is what you want while developing.

## Corpus scope (what is in force now)

| Set | Source | Notes |
|---|---|---|
| Master Directions | `BS_ViewMasterDirections.aspx` (default list) + `?did=432/433/434` (FEMA, different table layout) | `meta.entity` = the listing category (Commercial Banks, NBFCs, ...) |
| Master Circulars FY2026-27 | `BS_ViewMasterCirculardetails.aspx` year postbacks | `meta.legacy = true`; 12 of the 18 listed are in RBI's withdrawn list and are skipped |
| Notifications 2023-2026 | `NotificationUser.aspx` year postbacks | minus ids that are Master Directions / Circulars; minus titles with "Amendment" (`--include-amendments`) and auction / UNSC / UAPA notices (`--include-notices`) |
| Standalone circulars | `BS_ViewListofstandalonecirculars.aspx` | RBI's own list of circulars in force alongside the directions; `meta.standalone = true`; kept even if titled "Amendment" |
| FAQs | `FAQDisplay.aspx` | each question + answer is one chunk unit |

Every non-FAQ id is checked against `NotificationUserWithdrawnCircular.aspx`; a page that carries the
red "Withdrawn with effect from" banner (or the `WithdrawnCancelImage` background) is skipped at parse
time and recorded in `parse_report.json`. Circular Index rows (`BS_CircularIndexDisplay.aspx`, one
postback per year that occurs in the catalog) are left-joined by id for department and "meant for";
when a document is not in the index, the department comes from the code in its reference number
(`meta.department_source` says which). FAQ pages name no department; for FAQ listing categories
that belong to one department (Foreign Exchange Management, Payment and Settlement System, Debt
Manager to Government, Issuer of Currency, ...) it comes from `FAQ_CATEGORY_DEPARTMENT`
(`department_source = "faq_category"`); ambiguous categories (Commercial Banking, Research, ...)
stay without one.

## Crawling rules

`http.PoliteClient`: one request per second plus up to 0.5 s jitter, gzip, a generic browser
User-Agent, retries with exponential backoff on 5xx / 429 / network errors. HTTP 418 or the F5 block
page ("Unauthorised Access" title + "Support ID") raises `WafBlocked` and the crawl exits with code 3
at once; re-run later and it resumes from the cache. Responses are cached gzipped under
`data/raw/http/<sha256[:2]>/<sha256>.gz`, keyed by method + URL + the POST fields that matter
(`__VIEWSTATE` and friends are ignored), with one JSON line per response in `data/raw/manifest.jsonl`
(url, params, status, sha256, bytes, fetched_at). A cached request is never sent again; listings are
re-fetched only with `--refresh-listings`. Source URLs are kept on every document and chunk; the text
is never rewritten (see "Text fidelity").

## Files

```
data/raw/manifest.jsonl, data/raw/http/**.gz     HTTP cache
data/processed/catalog.jsonl                     every candidate, with `excluded` reason when out of scope
data/processed/crawl_report.json                 listing counts, exclusions, fetch failures
data/processed/docs/<id>.json                    {parser_version, raw_sha256, doc: ParsedDocument}
data/processed/parse_report.json                 per-document status: ok | withdrawn | empty | no_body | error
data/processed/chunks/<id>.json                  {chunker_version, doc_sha256, chunks: [ChunkRecord]}
data/processed/embeddings/<id>.npy (+ .json)     float32 (n_chunks, 384), L2-normalised, + input hash
data/processed/corpus_stats.json                 served by GET /api/corpus/stats
data/processed/timings.json                      wall time of the last run of each stage
data/index/bm25/                                 built by niyam.retrieval.lexical (see below)
```

Document ids: `md-<rbi id>`, `mc-<rbi id>`, `n-<rbi id>`, `faq-<rbi id>` (directions, circulars and
notifications share one id space on the site; FAQs have their own).

## Parsing (parse.py)

- Body: `tr.tablecontent2` (FAQs: `#example-min table.td`). The flattener walks the malformed HTML
  (`span > p` wrappers, tables nested in tables) into an ordered list of paragraphs, lists, tables,
  rules and footnotes.
- Removed as chrome / turned into metadata: the ToC table (`Table of Contents` / `Index`, or mostly
  `#` links), the "Previous Versions" link, the reference-number paragraph (`reference_no`), the date
  line (`issued_on`, plus every "(Updated as on ...)" -> `meta.updated_as_on`), repeated title lines.
- Covering letters (a salutation before the first `<hr>`): a level-1 section "Covering Letter"; the
  body after it is its own level-1 section, headed by the title as printed there.
- Headings: `p.head` / `h1-6`, or a short all-bold line styled like a heading, never right-aligned
  except an annex label (a right-aligned "Annex I" / "Appendix" opens its own scope; a centred title
  inside an annex nests under the label at level 2).
  Chapter / Part / Annex / Appendix / Schedule / "Section <roman>" and centred headings are level 1;
  other numbering styles (`A.`, `A.1`, `1.`, `1.1`, `(4)`, ...) nest in the order they first appear
  under the current level-1 heading. A numbered `p.head` inside a flat clause sequence ("2.", "3. Short
  Title", "4.") is a clause title, not a section, and stays a paragraph. Heading anchors (`<a id>`)
  become `Block.anchor` = `url#id`.
- Paragraph numbers as printed ("5.", "4.1", "(iv)", "(a)") go to `Block.number`.
- Tables: pipe-delimited rows with rowspan/colspan expanded; a single-cell first row is a caption
  line; leading header rows (`th`, `tr.head`, `td.head`, all-bold cells) are followed by `| --- |`;
  a single-cell last row is a note line. Single-column tables are layout and are unwrapped.
  `Sr. No. | Question | Response` tables (some FAQs) become question + answer items.
- Footnotes: in-text `sup` references become `[^N]` (N = the number as displayed; anchor ids differ);
  `p.footnote` paragraphs become `footnote` blocks (continuation paragraphs are merged).
- FAQs: a numbered or `?`-terminated bold / `p.head` line is a question (heading); other bold lines are
  section headings; the answer is everything up to the next question.
- Not ingested in this pass (measured in `corpus_stats.json -> coverage_gaps`): annex / appendix PDFs
  (`meta.annex_pdfs`) and formula images (`meta.has_formula_images`, `meta.n_images`; the text carries
  the marker `[image not reproduced]` where an image was).

## Chunking (chunker.py)

Token counts use the embedding model's own WordPiece tokenizer (`tokenizer.json` from the fastembed
cache; no ONNX session). Target 350 tokens, hard max 520, and the budget is lowered per section so
that `embed_text` (title + heading path + text) always fits the model's 512-token window. Rules:
never cross a level-1 heading (FAQs: never cross a question); pack whole blocks; when full, move the
break back to the start of the last top-level numbered clause if that leaves a reasonably full chunk;
keep a lead-in ending in ":" or a short heading-like line with what follows; merge pieces under 80
tokens into a neighbour from the same section; split an oversized paragraph by sentences and an
oversized table by rows, repeating caption + header rows in every piece; add ~15% overlap (tail
sentences of the previous chunk) only when a break falls inside one heading's text and not at a
clause boundary; append the text of footnotes a chunk refers to (footnotes over 120 tokens and
unreferenced footnotes go to a final "Footnotes" section instead). Splits reserve room for the
footnotes a piece may carry and for a deeper heading printed inline, so `text` never exceeds 520
tokens and `embed_text` (title line, heading path and, for FAQs, the question) stays within 510.

A chunk's `heading_path` is the common heading path of its contents; deeper headings it spans are
printed inline in `text`. `embed_text = title_line + "\n" + " > ".join(heading_path) + "\n" + text`,
where `title_line` is the title with ` [<entity>]` appended when the title does not already name the
entity, because many directions exist once per entity type with near-identical text.
`chunks.meta`: `entity`, `footnotes`, `footnotes_not_attached` (would have broken the size cap;
none in the current corpus), `has_table`, `split` (`sentences` / `table_rows`),
`overlap_tokens`, `anchor` (source URL with the nearest heading anchor), `chunker_version`.
`char_start` / `char_end` index into `"\n\n".join(block.text for block in doc.blocks)`.

## Embedding, load, index

- Embeddings: `niyam.retrieval.embedder.get_embedder().embed_passages()` (shared fastembed model,
  `BAAI/bge-small-en-v1.5`, no passage prefix), batches of 32, flushed every 256 texts.
- Load: one transaction per document: upsert `documents`, delete + insert its `chunks` with the
  vectors. `documents.content_hash` = sha256(parsed doc, chunk records, embedding input hash); an
  unchanged hash is skipped, so chunk ids stay stable. `--prune` deletes documents that left the corpus.
- Index: `niyam.retrieval.lexical.build_bm25_index()` (bm25s, persisted under `data/index/bm25/`,
  format owned by the retrieval package); skipped when its fingerprint matches the chunks table.

## Versions and supersession (versions.py)

`versions` runs after `load` and before `index` (the BM25 fingerprint includes `superseded_by`). It
changes only `documents.meta`; chunk ids, text and embeddings are untouched, and a second run updates
nothing. The full decision list, including same-title groups deliberately left alone, is written to
`data/processed/versions_report.json`; counts go to `corpus_stats.json` (`superseded_documents`,
`superseded_by_source`, `chunks_in_superseded_documents`, `pending_supersessions`).

`documents.meta` keys (absent when not applicable):

| key | meaning |
| --- | --- |
| `superseded_by` | id of the document that supersedes this one (the newest, if several) |
| `superseded_by_all` | every superseding document id (e.g. one 2023 direction repealed by six entity-specific ones) |
| `superseded_source` | `title_marker` / `repeal_statement` / `repeal_list` (explicit, from the documents) or `version_group` (title heuristic) |
| `superseded_evidence` | the sentence / list entry / rule that justifies it (<= 300 chars) |
| `superseded_from` | effective date, when the repeal states one |
| `pending_superseded_by` | `[{by, from, evidence}]` for repeals that take effect after the run date (not yet superseded) |
| `version_group`, `version_rule` | normalised title and `master_title` / `rate_change` for members of a version group |
| `document_kind` | `master_circular` / `master_direction` for notifications titled as one (earlier-year MCs arrive via the notification lists; `source_type` stays `notification`) |

Explicit evidence (the newer document, or RBI's title, says so) wins over the heuristic:
- `title_marker`: "... [superseded by X]" / "... (Supersedes X)" in a title.
- `repeal_statement`: repeal / supersession wording that cites the older document by a reference number
  carrying a year (A.P. (DIR Series) numbers restart yearly and are ignored), or by title plus date; or
  "supersede(s) all earlier instructions ... on the subject" for a Master Circular / Direction on
  exactly that subject.
- `repeal_list`: an entry in a list or table headed as repealed / superseded / withdrawn circulars.
- Never evidence: lists of circulars *consolidated*, supersession of specific paragraphs, citations
  after "vide" / "reflected in" / "replaced by" / "in terms of", table columns such as "Rationale for
  withdrawal", footnotes, FAQs, and anything citing a document not older than the citing one.

Heuristic `version_group`: same normalised title (case, punctuation and dashes ignored, digits kept),
title starting "Master Circular" / "Master Direction", one entity where known. The newest consolidated
member (MD or MC listing) is current; a notification is never current over it, and newer notifications
in the group (amending circulars) are left unmarked. Successive "... Change in rates" / "Change in Bank
Rate" notices also form groups (`rate_change`): each restates the complete rate set, so only the latest
is current. All other same-title groups (district formations, annual government-account notices, FPI
limits, ...) are left alone.

## Text fidelity

Text is reproduced from rbi.org.in without modification apart from whitespace normalisation, table
rendering, `[^N]` footnote markers and the image marker above. Acknowledgement: Reserve Bank of
India, https://www.rbi.org.in (each document keeps its source URL; `meta.source` states it).
