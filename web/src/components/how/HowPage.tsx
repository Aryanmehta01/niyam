import Link from "next/link";
import type { ReactNode } from "react";
import { Guilloche } from "@/components/guilloche/Guilloche";
import { Glyph } from "@/components/system/Glyph";
import { Folio } from "@/components/system/Label";
import { Plate } from "@/components/system/Plate";
import { cx } from "@/lib/format";
import { Diagram } from "./Diagram";
import styles from "./HowPage.module.css";
import { Models } from "./Models";

/* Every number on this page is a parameter from SPEC.md. Measured results live on /evals only. */

function Section({ n, id, label, title, children }: { n: string; id: string; label: string; title: ReactNode; children: ReactNode }) {
  return (
    <section className={cx("wrap", styles.section)} id={id} aria-labelledby={`${id}-title`}>
      <Folio n={n}>{label}</Folio>
      <div className={cx("grid", styles.sectionGrid)}>
        <h2 className={styles.h2} id={`${id}-title`}>
          {title}
        </h2>
        <div className={styles.sectionBody}>{children}</div>
      </div>
    </section>
  );
}

function Ledger({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className={styles.ledger}>
      {rows.map(([k, v]) => (
        <div key={k}>
          <dt>{k}</dt>
          <dd>{v}</dd>
        </div>
      ))}
    </dl>
  );
}

/** The chunker's size bounds on one ruled scale, 0 to the hard maximum. Drawn from the three spec values. */
function ChunkGauge() {
  const max = 520;
  const pos = (v: number) => `${(v / max) * 100}%`;
  return (
    <figure className={styles.gauge} aria-label="Chunk size bounds: minimum about 80 tokens, target about 350, hard maximum about 520">
      <div className={styles.gaugeBar} aria-hidden>
        <span className={styles.gaugeMerge} style={{ width: pos(80) }} />
        <span className={styles.gaugeTarget} style={{ left: pos(350) }} />
      </div>
      <ol className={styles.gaugeMarks} aria-hidden>
        <li style={{ left: 0 }}>
          <b>0</b>
        </li>
        <li style={{ left: pos(80) }}>
          <b>~80</b>
          <span>minimum</span>
        </li>
        <li style={{ left: pos(350) }} data-key>
          <b>~350</b>
          <span>target</span>
        </li>
        <li style={{ left: "100%" }} data-end>
          <b>~520</b>
          <span>hard max</span>
        </li>
      </ol>
      <figcaption className={styles.gaugeCaption}>Chunk size in tokens</figcaption>
    </figure>
  );
}

const CONFIGS: { id: string; name: string; blurb: string; rows: (string | null)[] }[] = [
  { id: "dense", name: "Dense", blurb: "Embedding search alone. The baseline the others are compared against.", rows: [null, "nearest by cosine", null, null] },
  { id: "bm25", name: "BM25", blurb: "Lexical search alone. Kept to show what the lexical arm contributes by itself.", rows: ["ranked by BM25", null, null, null] },
  { id: "hybrid", name: "Hybrid", blurb: "Both arms, merged by rank.", rows: ["top 50", "top 50", "RRF, k = 60", null] },
  { id: "hybrid_rerank", name: "Hybrid + rerank", blurb: "Both arms, merged, then re-scored against the question. The default.", rows: ["top 50", "top 50", "RRF, k = 60", "cross-encoder, fused top 30"] },
];

const CONFIG_STEPS = ["BM25 arm", "Dense arm", "Rank fusion", "Rerank"];

const LIMITS: [string, string][] = [
  [
    "Not legal advice, not the RBI",
    "Niyam is an independent retrieval system. It is not affiliated with the Reserve Bank of India, and nothing it returns is legal or compliance advice. The citation is there so you can read the source, and you should.",
  ],
  [
    "A cut-off, and a subset",
    "The corpus was crawled once. It holds master directions, master circulars, notifications and FAQs, not everything the RBI has published, and nothing issued after the crawl. The corpus page shows exactly what is in.",
  ],
  [
    "Superseded text sits beside current text",
    "When a direction has been amended or replaced, the old and the new version may both be indexed. Retrieval does not know which one is in force. Check the issue date on every citation.",
  ],
  [
    "Tables and footnotes chunk awkwardly",
    "A table too long for one chunk is split by row with its header repeated, and a footnote can land in a different chunk from the sentence it qualifies. An answer that turns on a table cell deserves a second look at the page.",
  ],
  [
    "Small models",
    "The embedder and the reranker are small models that run on a CPU, chosen to fit in limited memory with no GPU. That is a deliberate trade of retrieval quality for cost, and the evals page shows what it buys.",
  ],
  [
    "Verification is narrow",
    "It proves that the quoted words occur in the cited chunk. It does not prove that the sentence built on them reads them correctly. A quote can be real and the paraphrase around it wrong.",
  ],
  [
    "The abstention threshold is calibrated on little data",
    "The cut-off score below which the system refuses was tuned on a small golden set. It will sometimes refuse a question it could have answered and sometimes answer one it should have refused. Both rates are measured on the evals page.",
  ],
  [
    "Free-tier rate limits",
    "Answers are written by a language model on a free-tier quota. Under load a request can be slowed or turned away, and when the model cannot be reached you get the retrieved passages with no answer.",
  ],
];

export function HowPage() {
  return (
    <div className={styles.page}>
      <header className={cx("wrap", styles.hero)}>
        <Folio n="01">How it works</Folio>
        <div className={cx("grid", styles.heroGrid)}>
          <h1 className={cx("display", "press", styles.h1)}>
            How an answer
            <br />
            is built
          </h1>
          <div className={cx("rise", styles.heroSide)}>
            <p className={styles.lede}>
              Niyam is a retrieval pipeline with a language model at the end of it, not the other way round. Two indexes find
              passages, a cross-encoder orders them, one prompt writes from the best eight, and the server checks every quote
              against its source before anything is shown. This page is the whole mechanism, followed by what it gets wrong.
            </p>
            <Models />
          </div>
        </div>
      </header>

      <section className={cx("wrap", styles.figureSection)} aria-label="Architecture">
        <Folio n="02">Architecture</Folio>
        <div className={styles.figure}>
          <Diagram />
        </div>
      </section>

      <Section n="03" id="chunking" label="Chunking" title="Passages follow the document, not a character count">
        <p className={styles.prose}>
          A regulation is a tree of chapters, sections and numbered clauses, and a clause means little without the heading above
          it. The chunker walks that tree. Every chunk stays inside one top-level section and carries its full heading path, for
          example <span className={styles.path}>Chapter III › 12. KYC for individuals</span>.
        </p>
        <ChunkGauge />
        <Ledger
          rows={[
            ["Boundaries", "A chunk never crosses a top-level section boundary."],
            ["Size", "Target about 350 tokens, hard maximum about 520. Siblings under about 80 are merged."],
            ["Overlap", "About 15%, and only between chunks of the same section."],
            ["Clauses", "A numbered clause is not split mid-clause when that can be avoided."],
            ["Tables", "Kept whole when they fit. Otherwise split by row, with the header row repeated in each part."],
            [
              "Indexed text",
              <>
                The document title, then the heading path joined with <code>{" > "}</code>, then the text. That is what is embedded
                and what BM25 sees. The reader is shown the text alone.
              </>,
            ],
          ]}
        />
      </Section>

      <Section n="04" id="retrieval" label="Retrieval" title="Four configurations, switchable per request">
        <p className={styles.prose}>
          The pipeline is not one fixed path. Each request names a configuration, so the same question can be run through the
          baseline and through the full pipeline and the difference measured rather than asserted. Whatever the configuration,
          the model is given the top 8 chunks, at most 3 from any one document, with near-duplicates removed.
        </p>
        <div className={styles.configs}>
          {CONFIGS.map((c) => (
            <article key={c.id} className={styles.config} data-default={c.id === "hybrid_rerank" || undefined}>
              <p className={styles.configCode}>{c.id}</p>
              <h3 className={styles.configName}>{c.name}</h3>
              <p className={styles.configBlurb}>{c.blurb}</p>
              <ol className={styles.configSteps}>
                {c.rows.map((value, i) => (
                  <li key={CONFIG_STEPS[i]} data-off={value == null || undefined}>
                    <Glyph name={value == null ? "dash" : "check"} size={11} />
                    <span>
                      {CONFIG_STEPS[i]}
                      <span className="sr">{value == null ? ": not used" : ": "}</span>
                    </span>
                    {value != null && <i>{value}</i>}
                  </li>
                ))}
              </ol>
              <Link href={`/ask?config=${c.id}`} className={styles.configLink}>
                Ask with this <Glyph name="arrow" size={11} />
              </Link>
            </article>
          ))}
        </div>
      </Section>

      <Section n="05" id="verification" label="Citations" title="A citation is checked before you see it">
        <p className={styles.prose}>
          The model does not get to cite by gesture. For each claim it must return the id of the chunk and the exact words in that
          chunk it relies on. The server then checks its work.
        </p>
        <ol className={styles.steps}>
          <li>
            <b>The model returns structured output.</b> An answer in Markdown with <code>[1]</code>-style markers, and for each marker
            a chunk id and a quote.
          </li>
          <li>
            <b>Each quote is looked up in its chunk.</b> Whitespace and case are normalised and a small fuzzy tolerance is allowed.
            The quote must occur in the text of the chunk it names, not merely somewhere in the context.
          </li>
          <li>
            <b>A citation that fails is dropped.</b> It never reaches the page.
          </li>
          <li>
            <b>A sentence left with no citation is dropped.</b> An unsupported sentence is not shown with a warning. It is not shown.
          </li>
        </ol>
        <p className={styles.caveat}>
          What this proves is small and exact: the quoted words are in the cited passage. It does not prove the sentence is a
          correct reading of them. That is why every marker opens the passage with the quote underlined.
        </p>
      </Section>

      <Section n="06" id="abstention" label="Abstention" title="When it says not found">
        <p className={styles.prose}>
          A refusal is an output, not an error, and the system is built to produce it. It answers{" "}
          <span className={styles.notFound}>Not found in the indexed RBI documents</span> in any of three cases, and still shows the
          nearest passages so you can judge the miss.
        </p>
        <Ledger
          rows={[
            ["The model declines", "It reports that the context it was given does not answer the question."],
            ["Nothing survives", "Every citation failed verification, so no sentence is left standing."],
            [
              "Low confidence",
              <>
                The top rerank score is below <code>ABSTAIN_THRESHOLD</code>. The threshold is meant to be calibrated on the golden set,
                with the trade-off curve saved in the eval run; until a run has done that, a fixed default is used.
              </>,
            ],
            [
              "Model unreachable",
              <>
                The retrieved context is returned with the answer marked abstained, reason <code>llm_unavailable</code>.
              </>,
            ],
          ]}
        />
      </Section>

      <Section n="07" id="evaluation" label="Evaluation" title="Measured, with the failures left in">
        <p className={styles.prose}>
          The four configurations are run over a golden set of questions written against the corpus, including questions the
          corpus cannot answer. Gold is anchored to verbatim passage text rather than chunk ids, so it survives re-chunking: a
          retrieved chunk counts as relevant when it comes from the right document and covers at least 60% of the passage.
        </p>
        <Ledger
          rows={[
            ["Retrieval", "Recall@1, @5 and @10, hit@5, MRR@10, nDCG@10, latency p50 and p95."],
            ["Answers", "Faithfulness (Ragas), citation precision, answer correctness against a reference, abstention precision and recall."],
            ["Uncertainty", "Bootstrap 95% confidence intervals, seeded, on every retrieval metric."],
          ]}
        />
        <Link href="/evals" className={styles.evalsLink}>
          <span>See the measured results</span>
          <Glyph name="arrow" size={18} />
        </Link>
      </Section>

      <Guilloche seed={1949} shape="band" className={styles.band} />

      <section className={cx("wrap", styles.limits)} id="limitations" aria-labelledby="limitations-title">
        <Folio n="08">Limitations</Folio>
        <div className={cx("grid", styles.limitsHead)}>
          <h2 className={styles.limitsTitle} id="limitations-title">
            What it gets wrong
          </h2>
          <p className={styles.limitsLede}>
            Stated once, plainly. No measured figure appears in this list: the numbers are on the{" "}
            <Link href="/evals" className="link">
              evals page
            </Link>
            .
          </p>
        </div>
        <Plate tone="seal" legend="Read before relying on an answer" className={styles.limitsPlate}>
          <ol className={styles.limitList}>
            {LIMITS.map(([head, body], i) => (
              <li key={head}>
                <span className={styles.limitN}>{String(i + 1).padStart(2, "0")}</span>
                <h3 className={styles.limitHead}>{head}</h3>
                <p className={styles.limitBody}>{body}</p>
              </li>
            ))}
          </ol>
        </Plate>
      </section>
    </div>
  );
}
