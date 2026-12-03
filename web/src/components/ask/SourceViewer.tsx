"use client";

import { forwardRef, useEffect, useRef } from "react";
import { Passage } from "@/components/system/Passage";
import { Glyph } from "@/components/system/Glyph";
import { Plate } from "@/components/system/Plate";
import { useResource } from "@/lib/api/context";
import type { ChunkDetail, Citation, Hit, HitLite, NeighbourText } from "@/lib/api/types";
import { chunkRef, date, sourceType } from "@/lib/format";
import { locateQuote } from "./quote";
import styles from "./SourceViewer.module.css";

interface Props {
  chunkId: number | null;
  citation: Citation | null;
  /** What is already known about the chunk from the stream, shown until (or instead of) the full fetch. */
  hit: Hit | HitLite | null;
  pinned: boolean;
  onClose: () => void;
}

function neighbour(n: NeighbourText): string | null {
  if (!n) return null;
  return typeof n === "string" ? n : n.text;
}

/**
 * The source viewer: the cited chunk in its place in the document, with the verified quote
 * underlined and a link to the page on rbi.org.in. Text comes from GET /api/chunks/{id}.
 */
export const SourceViewer = forwardRef<HTMLElement, Props>(function SourceViewer({ chunkId, citation, hit, pinned, onClose }, ref) {
  const detail = useResource<ChunkDetail | null>(
    (api, signal) => (chunkId == null ? Promise.resolve(null) : api.chunk(chunkId, signal)),
    chunkId ?? "none",
  );

  const d = detail.status === "ready" ? detail.data : null;
  const full = hit && "text" in hit ? hit : null;
  const text = d?.text ?? full?.text ?? null;
  const title = d?.document.title ?? hit?.title ?? citation?.title ?? "";
  const path = d?.heading_path ?? hit?.heading_path ?? citation?.heading_path ?? [];
  const url = d?.document.url ?? full?.url ?? citation?.url ?? null;
  const issued = d?.document.issued_on ?? full?.issued_on ?? citation?.issued_on ?? null;
  const type = d?.document.source_type ?? full?.source_type ?? null;
  const dept = d?.document.department ?? full?.department ?? null;
  const span = text && citation ? locateQuote(text, citation.quote) : null;
  const prev = neighbour(d?.prev);
  const next = neighbour(d?.next);

  // Bring the quoted words into view inside the scrolling text box, without moving the page.
  const box = useRef<HTMLDivElement>(null);
  const markAt = span?.start ?? null;
  const loaded = text != null;
  useEffect(() => {
    const el = box.current;
    if (!el || !loaded) return;
    const m = el.querySelector("mark");
    el.scrollTop = m ? Math.max(0, m.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop - 56) : 0;
  }, [chunkId, markAt, loaded]);

  if (chunkId == null) {
    return (
      <Plate as="section" ref={ref} className={styles.viewer} legend="Source" aria-label="Source viewer">
        <p className={styles.empty}>
          Select a citation or any slip in the pipeline to read the passage in its document, with the quoted words marked.
        </p>
      </Plate>
    );
  }

  return (
    <Plate
      as="section"
      ref={ref}
      className={styles.viewer}
      legend={citation ? `Source for citation ${citation.marker}` : "Source"}
      serial={chunkRef(chunkId)}
      aria-label="Source viewer"
    >
      <header className={styles.head}>
        <p className={styles.kind}>
          {[type && sourceType(type), dept, issued && date(issued)].filter(Boolean).join(" · ") || " "}
        </p>
        <h2 className={styles.title}>{title}</h2>
        {path.length > 0 && (
          <ol className={styles.path} aria-label="Location in the document">
            {path.map((p, i) => (
              <li key={i}>{p}</li>
            ))}
          </ol>
        )}
      </header>

      {d?.document.superseded_by && (
        <p className={styles.superseded} role="note">
          Superseded. A newer document ({d.document.superseded_by}) replaces this one
          {d.document.superseded_evidence ? `: ${d.document.superseded_evidence}` : ""}. Do not rely on this text as current.
        </p>
      )}

      <div ref={box} className={styles.text} aria-busy={detail.status === "loading"}>
        {prev && (
          <p className={styles.around} aria-label="Preceding passage">
            {prev}
          </p>
        )}
        {text ? (
          <Passage text={text} mark={span} markClassName={styles.quote} className={styles.chunk} key={`${chunkId}:${span?.start ?? "-"}`} />
        ) : (
          <p className={styles.loading}>{detail.status === "error" ? "The passage text could not be loaded." : "Loading the passage"}</p>
        )}
        {next && (
          <p className={styles.around} aria-label="Following passage">
            {next}
          </p>
        )}
      </div>

      {citation && (
        <p className={styles.verdict} data-ok={span != null || undefined}>
          {span ? (
            <>
              <Glyph name="check" /> Quote for [{citation.marker}] found in this passage, underlined above.
            </>
          ) : text ? (
            <>
              <Glyph name="check" /> Verified by the server with its fuzzy tolerance. Quoted: <q>{citation.quote}</q>
            </>
          ) : null}
        </p>
      )}

      <footer className={styles.foot}>
        {url && (
          <a href={url} target="_blank" rel="noreferrer noopener" className={styles.open}>
            Open on rbi.org.in <Glyph name="out" />
          </a>
        )}
        {pinned && (
          <button type="button" className={styles.unpin} onClick={onClose}>
            Unpin <Glyph name="cross" size={10} />
          </button>
        )}
      </footer>
    </Plate>
  );
});
