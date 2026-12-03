"use client";

import Link from "next/link";
import { useMemo } from "react";
import { Guilloche, type GuillocheState } from "@/components/guilloche/Guilloche";
import { Glyph } from "@/components/system/Glyph";
import { Plate } from "@/components/system/Plate";
import { useApi } from "@/lib/api/context";
import type { Citation, Hit, RetrievalConfig } from "@/lib/api/types";
import { CONFIG_LABEL } from "@/lib/api/normalise";
import { cx, date, sourceType } from "@/lib/format";
import styles from "./AnswerPanel.module.css";
import { Markdown } from "./markdown";
import type { AskState } from "./useAsk";

interface Props {
  state: AskState;
  seed: number;
  serial: string;
  figure: GuillocheState;
  /** Citation whose thread is showing (hovered or pinned). */
  activeMarker: string | null;
  pinnedMarker: string | null;
  onCiteHover: (c: Citation | null) => void;
  onCiteSelect: (c: Citation) => void;
  onSelectChunk: (chunk: number) => void;
  onRetry: () => void;
  askHref: (question: string, config?: RetrievalConfig) => string;
}

/** `abstain_reason` is a fixed list on the server (backend/niyam/generation/abstain.py). */
const REASONS: Record<string, { title: string; body: string; service?: boolean }> = {
  no_results: {
    title: "Nothing was retrieved",
    body: "Neither search arm returned a passage for this question, so there was nothing to read and nothing to cite.",
  },
  low_retrieval_confidence: {
    title: "Below the confidence threshold",
    body: "The closest passage in the record scored below the confidence threshold, so no answer was written. A weak match is treated as no match.",
  },
  not_answerable: {
    title: "The retrieved passages do not answer this",
    body: "The model read the passages below and reported that they do not contain the answer. It is instructed to say so instead of filling the gap.",
  },
  no_verified_citations: {
    title: "No citation survived verification",
    body: "An answer was drafted, but none of the passages it quoted could be found word for word in the source, so the draft was withheld.",
  },
  llm_unavailable: {
    service: true,
    title: "The language model is unavailable",
    body: "Retrieval ran and the passages it found are listed below, but the model that writes the answer could not be reached. This says nothing about whether the record covers your question. Try again shortly.",
  },
  model_output_invalid: {
    service: true,
    title: "The model returned an unusable response",
    body: "Retrieval ran, but the model's output could not be parsed into an answer with citations, so nothing is shown. This says nothing about whether the record covers your question. Try again.",
  },
};

const UNKNOWN_REASON = {
  title: "No answer was written",
  body: "The system declined to answer this question from the indexed documents.",
  service: false,
};

function reasonCopy(code: string | null | undefined) {
  return (code && REASONS[code]) || UNKNOWN_REASON;
}

function nearestDocs(context: Hit[] | null) {
  const seen = new Set<string>();
  const out: Hit[] = [];
  for (const h of context ?? []) {
    if (seen.has(h.document_id)) continue;
    seen.add(h.document_id);
    out.push(h);
    if (out.length === 4) break;
  }
  return out;
}

export function AnswerPanel({ state, seed, serial, figure, activeMarker, pinnedMarker, onCiteHover, onCiteSelect, onSelectChunk, onRetry, askHref }: Props) {
  const { health } = useApi();
  const t = health?.abstain_threshold;
  // Say only what the API reports about the threshold: calibrated, or a default still waiting for an eval run.
  const threshold = !t?.source
    ? null
    : t.source === "fallback"
      ? "The threshold is a fixed default for now; it has not yet been calibrated on the evaluation set."
      : "The threshold was calibrated on the evaluation set.";
  const { phase, final, draft } = state;
  const byMarker = useMemo(() => new Map((final?.citations ?? []).map((c) => [String(c.marker), c])), [final]);
  const streaming = phase === "generating" && !final;
  const waiting = phase === "connecting" || phase === "retrieving" || (phase === "generating" && !draft);

  if (phase === "idle") {
    return (
      <Plate className={styles.plate} legend="Answer">
        <div className={styles.idle}>
          <p className={styles.idleLead}>Ask about a Reserve Bank of India regulation.</p>
          <p className={styles.idleBody}>
            The answer appears here with numbered citations. Each one is checked against the source before it is shown, and
            you can follow it to the exact clause.
          </p>
        </div>
      </Plate>
    );
  }

  if (phase === "no_recording") {
    return (
      <Plate className={styles.plate} legend="Sample-data mode">
        <div className={styles.notice}>
          <h2 className={styles.noticeTitle}>No recording for that question</h2>
          <p className={styles.noticeBody}>
            Without the API this page can only replay recorded questions. It cannot answer a new one, and it will not pretend
            to. These are the recordings on file:
          </p>
          <ul className={styles.recorded}>
            {state.recorded.map((r) => (
              <li key={r.slug}>
                <Link href={askHref(r.question, state.config)} className={styles.recordedLink}>
                  <Glyph name="arrow" />
                  <span>{r.question}</span>
                </Link>
              </li>
            ))}
          </ul>
        </div>
      </Plate>
    );
  }

  if (phase === "error") {
    return (
      <Plate className={styles.plate} legend="Request failed" tone="seal">
        <div className={styles.notice} role="alert">
          <h2 className={styles.noticeTitle}>The request did not complete</h2>
          <p className={styles.noticeBody}>{state.error}</p>
          <button type="button" className={styles.retry} onClick={onRetry}>
            Ask again <Glyph name="arrow" />
          </button>
        </div>
      </Plate>
    );
  }

  // An abstention replaces everything, including any draft that was streamed before it.
  if (final?.abstained) {
    const copy = reasonCopy(final.abstain_reason);
    const near = nearestDocs(state.context);
    return (
      <Plate className={cx(styles.plate, styles.abstain)} legend={copy.service ? "Service" : "Finding"} serial={`No. ${serial}`}>
        <div className={styles.abstainHead}>
          <Guilloche seed={seed} state={figure} className={styles.abstainFigure} />
          <div>
            <h2 className={styles.notFound}>
              {copy.service ? (
                <>
                  Could not answer <span>right now</span>
                </>
              ) : (
                <>
                  Not found in the <span>indexed record</span>
                </>
              )}
            </h2>
            <p className={styles.reasonTitle}>{copy.title}</p>
          </div>
        </div>
        <p className={styles.reasonBody}>
          {copy.body}
          {final.abstain_reason === "low_retrieval_confidence" && threshold ? ` ${threshold}` : null}
        </p>
        {near.length > 0 && (
          <section className={styles.near} aria-label="Nearest documents">
            <h3 className={styles.nearTitle}>{copy.service ? "Passages retrieved" : "Nearest documents, for reference"}</h3>
            <ol className={styles.nearList}>
              {near.map((h, i) => (
                <li key={h.chunk_id}>
                  <button type="button" className={styles.nearItem} onClick={() => onSelectChunk(h.chunk_id)}>
                    <span className={styles.nearN}>{String(i + 1).padStart(2, "0")}</span>
                    <span className={styles.nearText}>
                      <span className={styles.nearDoc}>{h.title}</span>
                      <span className={styles.nearMeta}>
                        {sourceType(h.source_type)} · {date(h.issued_on)} · {h.heading_path[h.heading_path.length - 1]}
                      </span>
                    </span>
                    <Glyph name="arrow" />
                  </button>
                </li>
              ))}
            </ol>
            <p className={styles.nearNote}>
              {copy.service
                ? "Retrieved for this question. No answer was built on them."
                : "These were the closest passages. They were judged not to answer the question."}
            </p>
          </section>
        )}
        {copy.service && (
          <button type="button" className={styles.retry} onClick={onRetry}>
            Ask again <Glyph name="arrow" />
          </button>
        )}
      </Plate>
    );
  }

  const marker = (id: string, key: string) => {
    const c = byMarker.get(id);
    if (!final || !c) {
      // Draft text, or a marker the server did not return a verified citation for.
      return (
        <span key={key} className={cx(styles.chip, styles.chipDraft)} aria-label={`citation ${id}, not yet verified`}>
          {id}
        </span>
      );
    }
    return (
      <button
        key={key}
        type="button"
        className={styles.chip}
        data-cite={id}
        data-on={activeMarker === id || undefined}
        data-pinned={pinnedMarker === id || undefined}
        aria-pressed={pinnedMarker === id}
        aria-label={`Citation ${id}: ${c.title}, ${c.heading_path.join(", ")}. Verified quote.`}
        onPointerEnter={(e) => e.pointerType === "mouse" && onCiteHover(c)}
        onPointerLeave={(e) => e.pointerType === "mouse" && onCiteHover(null)}
        onFocus={() => onCiteHover(c)}
        onBlur={() => onCiteHover(null)}
        onClick={() => onCiteSelect(c)}
      >
        {id}
      </button>
    );
  };

  return (
    <Plate
      className={styles.plate}
      legend={final ? "Answer" : streaming ? "Draft" : "Working"}
      serial={`No. ${serial}`}
    >
      {waiting ? (
        <div className={styles.waiting} role="status">
          <Guilloche seed={seed} state={figure} className={styles.waitFigure} />
          <p className={styles.waitLine}>
            {phase === "connecting" && "Sending the question"}
            {phase === "retrieving" && "Searching the record"}
            {phase === "generating" && "Reading the passages"}
            <span className={styles.dots} aria-hidden>
              <i />
              <i />
              <i />
            </span>
          </p>
        </div>
      ) : (
        <>
          {streaming && (
            <p className={styles.draftNote}>
              <i aria-hidden /> <strong>Unverified draft.</strong> Citations are checked when it is complete; anything that fails is removed.
            </p>
          )}
          <div className={cx(styles.answer, "read", streaming && styles.streaming)} aria-live="polite" aria-busy={streaming}>
            <Markdown source={final ? final.answer_markdown : draft} marker={marker} />
            {streaming && <span className={styles.caret} aria-hidden />}
          </div>
          {final && final.citations.length > 0 && (
            <section className={styles.cites} aria-label="Citations">
              <h3 className={styles.citesTitle}>
                <Glyph name="check" /> {final.citations.length} {final.citations.length === 1 ? "citation" : "citations"}, each quote found in its source
              </h3>
              <ol className={styles.citeList}>
                {final.citations.map((c) => {
                  const id = String(c.marker);
                  return (
                    <li key={id}>
                      <button
                        type="button"
                        className={styles.cite}
                        data-on={activeMarker === id || undefined}
                        data-pinned={pinnedMarker === id || undefined}
                        aria-pressed={pinnedMarker === id}
                        onPointerEnter={(e) => e.pointerType === "mouse" && onCiteHover(c)}
                        onPointerLeave={(e) => e.pointerType === "mouse" && onCiteHover(null)}
                        onFocus={() => onCiteHover(c)}
                        onBlur={() => onCiteHover(null)}
                        onClick={() => onCiteSelect(c)}
                      >
                        <span className={styles.citeN}>{id}</span>
                        <span className={styles.citeText}>
                          <span className={styles.citeDoc}>{c.title}</span>
                          <span className={styles.citeSec}>
                            {c.heading_path.join(" › ")} · {date(c.issued_on)}
                          </span>
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ol>
            </section>
          )}
          {final && (
            <p className={styles.colophon}>
              Retrieved with {CONFIG_LABEL[final.config]} · written by {final.model} · not legal advice
            </p>
          )}
        </>
      )}
    </Plate>
  );
}
