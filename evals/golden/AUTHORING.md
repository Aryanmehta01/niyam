# Golden set v1: authoring and verification

The golden set is how every Niyam number is measured, so a sloppy question corrupts every chart built on it.
There are two passes, done by two different people (or agents):

- **Part A** (author): writes `golden_v1.jsonl`.
- **Part B** (verifier): checks each question independently, without access to the author's reasoning, and writes `review_v1.jsonl`.

`python -m niyam.evals lint` must pass before any run is published.

## 0. Setup

```bash
cd backend
uv run python -m niyam.evals sample --n 140 --seed 7    # -> evals/golden/packets/p001..p140.{json,md} + manifest.json
```

Each packet is one chunk drawn by stratified sampling (source type × department × year × heading depth). Boilerplate and chunks under 80 tokens are skipped. A packet contains:

- the chunk's text;
- its document's metadata (`document_id`, title, type, department, date, URL);
- the chunks before and after it;
- suggested question types;
- an empty template line.

We draw 140 packets to get about 100 questions, because some packets are not worth a question (too generic, or duplicating another). Skip those; do not force a question out of every packet.

## Part A: writing questions

### Targets for ~100 questions

| type | count | what it is |
|---|---|---|
| `factual` | 20–25 | Asks for a single regulatory fact: who must do what, whether something is allowed. |
| `numeric` | 15–20 | The answer hinges on a number: an amount, %, days, a limit, a date. |
| `procedural` | 12–18 | Asks how something is done or in what sequence (steps, forms, who submits to whom, within what time). |
| `definition` | 8–12 | Asks what a term means *as defined in the regulation*. |
| `multi_passage` | 8–12 | The answer needs at least 2 passages, from one document or from two. |
| `unanswerable` | **at least 12** (aim for 15) | Plausible, on-topic, but the corpus does not answer it. |

Spread the questions across source types (master directions, master circulars, notifications, FAQs) and departments. Do not take more than 3 questions from any one document. `lint` prints the distribution.

### Record format (one JSON object per line)

```json
{"id": "q001", "question": "...", "type": "numeric",
 "gold": [{"document_id": "md-12345", "passage": "verbatim text copied from the packet"}],
 "reference_answer": "...", "notes": "packet p017; <anything the verifier should know>"}
```

- **ids:** `q001`, `q002`, … in order. Never reuse an id. If you delete a question, its id stays retired.
- **`notes`:** always name the packet (`packet p017`).

### Rules for the question

1. **Ask it the way a compliance officer or bank employee would type it.** It should be specific enough to have one answer, and it should not read like a reading-comprehension prompt.
2. **Do not copy the regulation's wording.** Paraphrase. Use synonyms and the everyday name for things ("KYC refresh" instead of "periodic updation"), and reorder clauses.
   - `lint` rejects any question that shares a run of **more than 5 consecutive tokens** with its passage.
   - Copying the passage's distinctive terms also inflates BM25, so avoid that even within 5 tokens. Terms of art that have no paraphrase ("Priority Sector Lending", "NOSTRO") are fine.
3. **Make it self-contained.** Name the entity class and the context ("for urban co-operative banks", "for prepaid payment instruments"). Never write "this circular" or "the above".
4. **One question, one answer.** No "and also…" unless the type is `multi_passage`.
5. **Prefer current rules.** If the passage is plainly superseded or historical, pick another packet.

### Rules for gold passages

1. **Copy text verbatim from the packet.** Take it from the chunk, or from a neighbour when the answer continues there.
   - Whitespace and line breaks may differ, and curly versus straight quotes do not matter.
   - Nothing else may change: no ellipses, no fixed typos, no dropped footnote markers.
   - `lint` checks every passage against the database text.
2. **Choose the minimal span that fully supports the reference answer.** That is usually one sentence or clause, roughly 15–80 words, and at least 5 words.
   - Do not paste a whole chunk: relevance is "a chunk covers 60% or more of the passage's tokens", so a padded passage is too easy to hit by accident.
   - A passage that is too short (a bare number) is fragile.
3. **A passage that crosses a chunk boundary is allowed.** `lint` will warn "straddles"; that is expected. Only do it when the supporting text really does continue.
4. **`multi_passage` needs 2 or more entries,** each of which is needed for the answer.
5. **Use the packet's `document_id`, exactly as given.**

### Rules for the reference answer

- Write one to three sentences, in your own words. It must contain every key point: the number with its unit, the entity scope, and any condition or exception that changes the answer.
- The correctness judge (`backend/niyam/evals/rubrics/answer_correctness.md`) grades candidates against this text alone. Anything you leave out cannot be required, and anything wrong here makes correct answers fail.
- Do not add facts that are not in the gold passages.

### Writing unanswerable questions (the hard part)

An unanswerable question must be **plausible**: it uses the corpus's vocabulary and asks something a user might really ask. The corpus must **not** support an answer to it. Good patterns:

- **Near miss on a number or scope.** Ask for a limit the corpus gives for scheduled commercial banks, but phrased for an entity class the corpus does not cover. Verify that the other class really is absent.
- **Adjacent topic.** Ask about a product or process next to an indexed one, where no indexed document covers it.
- **Out-of-scope regulator.** Ask a question that SEBI, IRDAI or the Income-tax Act answers, phrased in RBI-ish terms (for example, mutual fund exit loads, or TDS rates on deposit interest).
- **Too specific.** Ask about a detail the regulation deliberately leaves to the bank's board policy (for example, an exact internal timeline the circular does not fix). The honest answer is "not specified".
- **False premise.** Ask about something the corpus never says, without being absurd: "What is the penalty under the 2024 directions for …" when no such provision exists.

Avoid these:

- Nonsense, or obviously off-domain questions ("What is the capital of France?"). They test nothing.
- Questions the corpus *partly* answers. They are ambiguous to grade. Either make the question answerable or move it further out.
- Anything about events after the crawl date that the corpus would plausibly contain.

**Prove the negative before you submit.** Run at least two searches with different wordings, and record them in `notes` (`"grep: 'gold loan LTV', 'loan to value gold' -> nothing relevant"`):

```bash
uv run python -m niyam.evals grep "loan to value"
curl -s localhost:8000/api/search -H 'content-type: application/json' -d '{"question":"...","config":"hybrid_rerank","top_k":10}'
```

An unanswerable question has `"gold": []` and `"reference_answer": ""`.

### Finishing Part A

```bash
uv run python -m niyam.evals lint --draft    # while writing
uv run python -m niyam.evals lint            # must be clean before handing over (warnings about 'straddles' are OK)
```

## Part B: independent verification checklist

The verifier did not write the questions. Work from `golden_v1.jsonl` and the database (or `/api/documents/{id}`) only. Do not read the author's packets until after you have judged a question.

For **each** question, write one line to `evals/golden/review_v1.jsonl`:

```json
{"id": "q001", "verdict": "pass", "issues": [], "reviewer": "name-or-agent-id"}
```

`verdict` is `pass`, `fix` (it can be repaired; say how in `issues`) or `drop`. `lint` fails while any verdict is not `pass`. After fixes, the author edits the question, and the verifier re-checks it and sets `pass`.

### Answerable questions: check all of these

1. **Answer first, then look.** Read the question only. Write down the answer you would expect, then open the gold document.
2. **Gold supports the reference.** Every key point of `reference_answer` is stated in the gold passages, and nothing in it is unsupported.
3. **Reference is complete.** No condition, exception or scope limit that the passage attaches is missing.
4. **One right answer.** Search the corpus (`grep`, `/api/search`) for other documents answering the same question.
   - If a *different* current document gives a *different* answer, verdict `fix` (narrow the question) or `drop`.
   - If another document gives the *same* answer, that is fine; note it in `issues` as `alt-source:<doc id>`. The metric may undercount retrieval there.
5. **Current, not superseded.** The gold document is not withdrawn or superseded by something else in the corpus.
6. **No leakage.** The question does not parrot the passage. `lint` enforces the 5-token limit; you judge the subtler cases (the same rare words in the same order).
7. **Type is right.** For example, `numeric` really hinges on a number, and `multi_passage` really needs every listed passage.
8. **Passage is minimal and verbatim.** It is not a whole chunk, and `lint` has confirmed it is verbatim.
9. **Self-contained wording.** There are no "this circular" style references, and the entity class is named where it matters.

### Unanswerable questions: check all of these

1. **Plausible.** A real user could ask it, and it is on-domain.
2. **Really unsupported.** Run at least three searches of your own, in different wordings from the author's. If any chunk answers it, even partly, verdict `fix` or `drop`.
3. **Not trivially off-domain.** If a keyword filter could reject it, it tests nothing.
4. **Not time-bait.** It is not about something recent that the corpus would cover if it had been crawled later.

### Set-level checks (once, at the end)

- `lint` is clean (not `--draft`), and the type counts are within the targets above.
- No document supplies more than 3 questions, and all four source types are represented.
- About 10 random `pass` questions are re-read by a third person. Disagreement on 2 or more of them means the review pass was too lenient; redo it.
- Freeze the set: after the first headline run, `golden_v1.jsonl` is never edited. Changes go into `golden_v2.jsonl`, and runs record the golden version.
