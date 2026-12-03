"use client";

import { useEffect, useRef, type CSSProperties, type KeyboardEvent } from "react";
import { Markdown } from "@/components/ask/markdown";
import { Glyph } from "@/components/system/Glyph";
import { CONFIG_LABEL, bestGoldRank } from "@/lib/api/normalise";
import type { EvalQuestion, EvalQuestionConfig, EvalRun, RetrievalConfig } from "@/lib/api/types";
import { chunkRef, cx, int, ms, pct, ratio, score as fmtScore } from "@/lib/format";
import styles from "./DrillDown.module.css";
import { AbstainCell, RankCell } from "./Cells";
import { UNANSWERABLE, abstainedOf, hasAnswer, typeLabel } from "./shared";

interface Props {
  run: EvalRun;
  configs: RetrievalConfig[];
  question: EvalQuestion;
  topK: number;
  position: string | null;
  onClose: () => void;
  onPrev: () => void;
  onNext: () => void;
}

function Diamond() {
  return (
    <svg className={styles.diamond} width="8" height="8" viewBox="0 0 8 8" aria-hidden focusable="false">
      <path d="M4 0L8 4 4 8 0 4z" />
    </svg>
  );
}

/** Whatever the judge left behind, shown as it is: only plain values, no guessing at structure. */
function plainEntries(v: unknown): [string, string][] {
  if (v == null) return [];
  if (typeof v !== "object") return [["value", String(v)]];
  return Object.entries(v as Record<string, unknown>)
    .filter(([, x]) => typeof x === "string" || typeof x === "number" || typeof x === "boolean")
    .slice(0, 6)
    .map(([k, x]) => [k.replace(/_/g, " "), typeof x === "number" ? String(Math.round(x * 1000) / 1000) : String(x)]);
}

function ConfigRecord({ c, pc, unanswerable, topK }: { c: RetrievalConfig; pc: EvalQuestionConfig | undefined; unanswerable: boolean; topK: number }) {
  if (!pc) {
    return (
      <section className={styles.config} aria-label={CONFIG_LABEL[c]}>
        <header className={styles.configHead}>
          <span className={styles.configCode}>{c}</span>
          <h3 className={styles.configName}>{CONFIG_LABEL[c]}</h3>
        </header>
        <p className={styles.absent}>This question was not run under this configuration.</p>
      </section>
    );
  }

  const best = bestGoldRank(pc.ranks_of_gold);
  const goldRanks = new Set(pc.ranks_of_gold.filter((r): r is number => r != null));
  const retrieved = pc.retrieved.slice().sort((a, b) => a.rank - b.rank);
  const top = Math.max(0, ...retrieved.map((r) => Math.abs(r.score ?? 0)));
  const abstained = abstainedOf(pc);
  const answer = pc.answer && typeof pc.answer === "object" ? pc.answer : null;
  const text = typeof pc.answer === "string" ? pc.answer : (answer?.answer_markdown ?? "");
  const anyRelevant = retrieved.some((r) => r.relevant);
  const judged = plainEntries(answer?.correctness);

  return (
    <section className={styles.config} aria-label={CONFIG_LABEL[c]}>
      <header className={styles.configHead}>
        <span className={styles.configCode}>{c}</span>
        <h3 className={styles.configName}>{CONFIG_LABEL[c]}</h3>
        <span className={styles.configCell}>{unanswerable ? <AbstainCell abstained={abstained} /> : <RankCell rank={best} />}</span>
      </header>

      <p className={styles.finding} data-tone={unanswerable ? "plain" : best == null ? "bad" : "gold"}>
        {unanswerable
          ? "No gold passage: nothing in the corpus answers this."
          : best == null
            ? `Gold passage not found in the top ${int(topK)}.`
            : pc.ranks_of_gold.length > 1
              ? `Gold passages found at ${pc.ranks_of_gold.map((r) => (r == null ? "miss" : `rank ${r}`)).join(", ")}.`
              : `Gold passage found at rank ${best}.`}
      </p>

      <dl className={styles.stats}>
        {!unanswerable && pc.rr != null && (
          <div>
            <dt>RR</dt>
            <dd>{ratio(pc.rr)}</dd>
          </div>
        )}
        {!unanswerable && pc.recall_at_5 != null && (
          <div>
            <dt>R@5</dt>
            <dd>{pct(pc.recall_at_5, 0)}%</dd>
          </div>
        )}
        {(pc.top_score ?? answer?.top_score) != null && (
          <div>
            <dt>Top score</dt>
            <dd>{fmtScore((pc.top_score ?? answer?.top_score) as number)}</dd>
          </div>
        )}
        {pc.latency_ms != null && (
          <div>
            <dt>Latency</dt>
            <dd>{ms(pc.latency_ms)}</dd>
          </div>
        )}
      </dl>

      <table className={styles.list}>
        <caption className="sr">
          Retrieved under {CONFIG_LABEL[c]}, in rank order
        </caption>
        <thead>
          <tr>
            <th scope="col">#</th>
            <th scope="col">Chunk</th>
            <th scope="col">Document</th>
            <th scope="col" className={styles.numCol}>
              Score
            </th>
            <th scope="col">
              <span className="sr">Gold</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {retrieved.map((r) => {
            const found = goldRanks.has(r.rank);
            return (
              <tr key={`${r.rank}-${r.chunk_id}`} data-gold={r.relevant || found ? "" : undefined}>
                <td className={styles.rankCol}>{String(r.rank).padStart(2, "0")}</td>
                <td>{chunkRef(r.chunk_id)}</td>
                <td className={styles.docCol} title={r.document_id}>
                  <span>{r.document_id}</span>
                </td>
                <td className={styles.numCol}>
                  {r.score != null ? fmtScore(r.score) : "—"}
                  {r.score != null && top > 0 && <i className={styles.scoreBar} style={{ "--w": `${(Math.abs(r.score) / top) * 100}%` } as CSSProperties} />}
                </td>
                <td className={styles.goldCol}>
                  {(r.relevant || found) && (
                    <>
                      <Diamond />
                      <span>{r.relevant ? "gold" : "found"}</span>
                    </>
                  )}
                </td>
              </tr>
            );
          })}
          {retrieved.length === 0 && (
            <tr>
              <td colSpan={5} className={styles.absent}>
                Nothing was retrieved.
              </td>
            </tr>
          )}
        </tbody>
      </table>
      {!unanswerable && best != null && !anyRelevant && (
        <p className={styles.footnote}>No single chunk holds the passage: it is covered by several chunks together, complete at the rank marked found.</p>
      )}

      <div className={styles.answer}>
        <p className={styles.answerHead}>Answer</p>
        {!hasAnswer(pc) ? (
          <p className={styles.absent}>No answer was generated under this configuration.</p>
        ) : (
          <>
            <p
              className={styles.outcome}
              data-tone={abstained == null ? "plain" : abstained === unanswerable ? "ok" : "bad"}
            >
              {abstained == null
                ? "Outcome not recorded."
                : abstained
                  ? unanswerable
                    ? "Refused, correctly: the question is unanswerable."
                    : "Refused, wrongly: the question is answerable."
                  : unanswerable
                    ? "Answered a question the corpus cannot answer."
                    : "Answered."}
              {answer?.abstain_reason && <span> Reason recorded: {answer.abstain_reason.replace(/_/g, " ")}.</span>}
            </p>
            <dl className={styles.stats}>
              <div>
                <dt>Faithfulness</dt>
                <dd>{pc.faithfulness != null ? ratio(pc.faithfulness) : "—"}</dd>
              </div>
              {answer?.model && (
                <div>
                  <dt>Model</dt>
                  <dd>{answer.model}</dd>
                </div>
              )}
              {judged.map(([k, v]) => (
                <div key={k}>
                  <dt>{k}</dt>
                  <dd>{v}</dd>
                </div>
              ))}
            </dl>
            {text.trim() ? (
              <div className={styles.text}>
                <Markdown
                  source={text}
                  marker={(m, key) => (
                    <sup key={key} className={styles.cite}>
                      {m}
                    </sup>
                  )}
                />
              </div>
            ) : (
              <p className={styles.absent}>{abstained ? "No answer text: it refused." : "No answer text was stored."}</p>
            )}
            {answer?.citations && answer.citations.length > 0 && (
              <ul className={styles.cites} aria-label="Citations">
                {answer.citations.map((ct) => (
                  <li key={`${ct.marker}-${ct.chunk_id}`} data-gold={ct.relevant ? "" : undefined}>
                    <span className={styles.cite}>{ct.marker}</span>
                    <span>{chunkRef(ct.chunk_id)}</span>
                    <span className={cx(styles.citeFlag, ct.verified === false && styles.citeBad)}>
                      {ct.verified == null ? "quote unchecked" : ct.verified ? "quote verified" : "quote not verified"}
                    </span>
                    <span className={cx(styles.citeFlag, ct.relevant === false && styles.citeOff)}>
                      {ct.relevant == null ? "" : ct.relevant ? "holds gold" : "not gold"}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </div>
    </section>
  );
}

/**
 * The full record for one question: per configuration, what was retrieved and in what order,
 * where the gold passage sat, and what was answered. A modal drawer so it works at every width.
 */
export function DrillDown({ configs, question, topK, position, onClose, onPrev, onNext }: Props) {
  const ref = useRef<HTMLDialogElement>(null);
  const unanswerable = question.type === UNANSWERABLE;

  useEffect(() => {
    const el = ref.current;
    // No close on cleanup: unmounting removes the element, and closing here would fire `close`
    // (and so clear the selection) when React re-runs effects in development.
    if (el && !el.open) el.showModal();
  }, []);

  const onKey = (e: KeyboardEvent<HTMLDialogElement>) => {
    if (e.altKey || e.metaKey || e.ctrlKey) return;
    if (e.key === "ArrowRight") {
      e.preventDefault();
      onNext();
    } else if (e.key === "ArrowLeft") {
      e.preventDefault();
      onPrev();
    }
  };

  return (
    <dialog
      ref={ref}
      className={styles.dialog}
      aria-labelledby="evals-drill-title"
      onClose={onClose}
      onClick={(e) => {
        // A click on the backdrop lands on the dialog element itself.
        if (e.target === e.currentTarget) onClose();
      }}
      onKeyDown={onKey}
    >
      <div className={styles.sheet}>
        <header className={styles.top}>
          <p className={styles.crumbs}>
            <span className={styles.qid}>{question.id}</span>
            <span className={styles.qtype} data-un={unanswerable ? "" : undefined}>
              {typeLabel(question.type)}
            </span>
            {position && <span>{position}</span>}
          </p>
          <div className={styles.nav}>
            <button type="button" className={styles.navButton} onClick={onPrev} aria-label="Previous question">
              <Glyph name="arrow" style={{ transform: "scaleX(-1)" }} />
            </button>
            <button type="button" className={styles.navButton} onClick={onNext} aria-label="Next question">
              <Glyph name="arrow" />
            </button>
            <button type="button" className={cx(styles.navButton, styles.close)} onClick={onClose} autoFocus>
              <span>Close</span>
              <Glyph name="cross" />
            </button>
          </div>
        </header>

        <div className={styles.lead}>
          <h2 id="evals-drill-title" className={styles.question}>
            {question.question}
          </h2>
          <p className={styles.leadNote}>
            {unanswerable
              ? "This question is in the set to test refusal. A correct system retrieves nothing useful and says so."
              : "Rows in gold are the chunks that hold the gold passage. Everything else is what the configuration ranked instead."}
          </p>
        </div>

        <div className={styles.configs} data-n={configs.length}>
          {configs.map((c) => (
            <ConfigRecord key={c} c={c} pc={question.per_config[c]} unanswerable={unanswerable} topK={topK} />
          ))}
        </div>
      </div>
    </dialog>
  );
}
