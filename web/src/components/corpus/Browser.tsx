"use client";

import { useSearchParams } from "next/navigation";
import { useEffect, useId, useState, type FormEvent } from "react";
import { Glyph } from "@/components/system/Glyph";
import { Specimen, SpecimenTag } from "@/components/system/Specimen";
import { Passage } from "@/components/system/Passage";
import { useResource } from "@/lib/api/context";
import type { Bucket } from "@/lib/api/normalise";
import type { DocumentMeta } from "@/lib/api/types";
import { chunkRef, cx, date, int, sourceType } from "@/lib/format";
import styles from "./Browser.module.css";

const PAGE_SIZE = 25;
const DEBOUNCE_MS = 300;
const KNOWN_TYPES = ["master_direction", "master_circular", "notification", "faq"];
const CHUNK_FOLD = 12;

/**
 * The browser's state lives in the URL (?query=&type=&page=) so a filtered list can be linked.
 * Written through the History API, which Next keeps in step with useSearchParams without a
 * round trip to the server. Other parameters (such as ?sample=1) are left alone.
 */
function writeUrl(patch: { query?: string; type?: string; page?: number }, mode: "push" | "replace") {
  const p = new URLSearchParams(window.location.search);
  const set = (key: string, value: string | undefined) => {
    if (value) p.set(key, value);
    else p.delete(key);
  };
  if (patch.query !== undefined) set("query", patch.query);
  if (patch.type !== undefined) set("type", patch.type);
  if (patch.page !== undefined) set("page", patch.page > 1 ? String(patch.page) : undefined);
  const qs = p.toString();
  const url = `${window.location.pathname}${qs ? `?${qs}` : ""}`;
  if (mode === "push") window.history.pushState(null, "", url);
  else window.history.replaceState(null, "", url);
}

function toTop() {
  document.getElementById("documents")?.scrollIntoView({ block: "start" });
}

export function Browser({ byType }: { byType: Bucket[] }) {
  const params = useSearchParams();
  const query = params.get("query") ?? "";
  const type = params.get("type") ?? "";
  const page = Math.max(1, Number.parseInt(params.get("page") ?? "1", 10) || 1);
  const searchId = useId();

  // The text box is ahead of the URL while the reader types. When the URL changes for any other
  // reason (back, a link from the figures above) the box follows it.
  const [draft, setDraft] = useState(query);
  const [sync, setSync] = useState({ seen: query, pushed: query });
  if (sync.seen !== query) {
    setSync({ seen: query, pushed: sync.pushed });
    if (query !== sync.pushed) setDraft(query);
  }

  const [attempt, setAttempt] = useState(0);
  const [open, setOpen] = useState<string | null>(null);

  const commit = (value: string) => {
    const next = value.trim();
    if (next === query) return;
    setSync((s) => ({ ...s, pushed: next }));
    writeUrl({ query: next, page: 1 }, "replace");
  };

  useEffect(() => {
    const next = draft.trim();
    if (next === query) return;
    const timer = setTimeout(() => {
      setSync((s) => ({ ...s, pushed: next }));
      writeUrl({ query: next, page: 1 }, "replace");
    }, DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [draft, query]);

  const list = useResource(
    (api, signal) => api.documents({ query: query || undefined, source_type: type || undefined, limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE }, signal),
    `${query}\n${type}\n${page}\n${attempt}`,
  );

  const types = [...KNOWN_TYPES, ...byType.map((b) => b.key).filter((k) => !KNOWN_TYPES.includes(k))];
  if (type && !types.includes(type)) types.push(type);
  const countOf = (key: string) => byType.find((b) => b.key === key)?.count;
  const allCount = byType.length ? byType.reduce((s, b) => s + b.count, 0) : undefined;

  const total = list.status === "ready" ? list.data.total : null;
  const items = list.status === "ready" ? list.data.items : [];
  const pages = total != null ? Math.max(1, Math.ceil(total / PAGE_SIZE)) : null;
  const first = (page - 1) * PAGE_SIZE + 1;
  const filtered = Boolean(query || type);

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    commit(draft);
  };
  const setType = (next: string) => {
    if (next !== type) writeUrl({ type: next, page: 1 }, "push");
  };
  const go = (next: number) => {
    writeUrl({ page: next }, "push");
    toTop();
  };
  const clear = () => {
    setDraft("");
    setSync((s) => ({ ...s, pushed: "" }));
    writeUrl({ query: "", type: "", page: 1 }, "push");
  };

  return (
    <div className={styles.browser}>
      <div className={styles.controls}>
        <form className={styles.search} role="search" onSubmit={onSubmit}>
          <label htmlFor={searchId} className={styles.searchLabel}>
            Search the record
          </label>
          <input
            id={searchId}
            className={styles.input}
            type="search"
            name="query"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="Find a document"
            autoComplete="off"
            spellCheck={false}
            enterKeyHint="search"
          />
          <button type="submit" className={styles.go} aria-label="Search">
            <Glyph name="enter" size={13} />
          </button>
        </form>

        <div className={styles.filter} role="radiogroup" aria-label="Source type">
          {["", ...types].map((key) => {
            const count = key ? countOf(key) : allCount;
            return (
              <button
                key={key || "all"}
                type="button"
                role="radio"
                aria-checked={type === key}
                className={styles.option}
                onClick={() => setType(key)}
              >
                <span className={styles.optionName}>{key ? sourceType(key) : "All types"}</span>
                {count != null && <span className={styles.optionCount}>{int(count)}</span>}
              </button>
            );
          })}
        </div>
      </div>

      <p className={styles.summary} role="status" aria-live="polite">
        {list.status === "loading" && <span>Loading documents</span>}
        {list.status === "error" && <span>The list could not be loaded</span>}
        {list.status === "ready" && total != null && (
          <>
            <span className={styles.summaryMain}>
              {items.length > 0 ? (
                <>
                  <b>
                    {int(first)}–{int(first + items.length - 1)}
                  </b>{" "}
                  of <b>{int(total)}</b> {total === 1 ? "document" : "documents"}
                </>
              ) : (
                <>
                  <b>{int(total)}</b> documents
                </>
              )}
              {query && <> matching “{query}”</>}
              {type && <> · {sourceType(type)}</>}
            </span>
            <SpecimenTag />
          </>
        )}
        {filtered && (
          <button type="button" className={styles.clear} onClick={clear}>
            Clear <Glyph name="cross" size={9} />
          </button>
        )}
      </p>

      <div className={styles.head} aria-hidden>
        <span>No.</span>
        <span>Title</span>
        <span>Type</span>
        <span>Department</span>
        <span>Reference</span>
        <span>Issued</span>
        <span className={styles.right}>Chunks</span>
        <span className={styles.right}>Source</span>
      </div>

      {list.status === "loading" && (
        <ol className={styles.rows} aria-hidden>
          {Array.from({ length: 6 }, (_, i) => (
            <li key={i} className={cx(styles.row, styles.ghost)}>
              <span className={styles.n}>{String(first + i).padStart(2, "0")}</span>
              <span className={styles.ghostLine} style={{ width: `${62 - ((i * 13) % 31)}%` }} />
            </li>
          ))}
        </ol>
      )}

      {list.status === "error" && (
        <div className={styles.notice} role="alert">
          <p className={styles.noticeTitle}>The document list could not be loaded.</p>
          <p className={styles.noticeBody}>{list.error}</p>
          <button type="button" className={styles.action} onClick={() => setAttempt((n) => n + 1)}>
            Try again
          </button>
        </div>
      )}

      {list.status === "ready" && items.length === 0 && (
        <div className={styles.notice}>
          {total != null && total > 0 ? (
            <>
              <p className={styles.noticeTitle}>There is no page {int(page)}.</p>
              <p className={styles.noticeBody}>
                This list has {int(total)} {total === 1 ? "document" : "documents"} on {int(pages ?? 1)} {pages === 1 ? "page" : "pages"}.
              </p>
              <button type="button" className={styles.action} onClick={() => go(1)}>
                Go to page 1
              </button>
            </>
          ) : (
            <>
              <p className={styles.noticeTitle}>{filtered ? "No document in the record matches." : "The record is empty."}</p>
              <p className={styles.noticeBody}>
                {filtered
                  ? "That means it is not indexed here. It does not mean the RBI has not published it."
                  : "No documents have been ingested yet."}
              </p>
              {filtered && (
                <button type="button" className={styles.action} onClick={clear}>
                  Clear the search and filter
                </button>
              )}
            </>
          )}
        </div>
      )}

      {list.status === "ready" && items.length > 0 && (
        <Specimen size="md">
          <ol className={styles.rows} start={first}>
            {items.map((doc, i) => (
              <Row key={doc.id} doc={doc} n={first + i} open={open === doc.id} onToggle={() => setOpen((cur) => (cur === doc.id ? null : doc.id))} />
            ))}
          </ol>
        </Specimen>
      )}

      {pages != null && pages > 1 && (
        <nav className={styles.pager} aria-label="Pages of documents">
          <button type="button" className={styles.pageBtn} disabled={page <= 1} onClick={() => go(page - 1)}>
            <Glyph name="arrow" size={11} style={{ transform: "scaleX(-1)" }} /> Previous
          </button>
          <p className={styles.pageNow}>
            Page <b>{int(Math.min(page, pages))}</b> of {int(pages)}
          </p>
          <button type="button" className={styles.pageBtn} disabled={page >= pages} onClick={() => go(page + 1)}>
            Next <Glyph name="arrow" size={11} />
          </button>
        </nav>
      )}
    </div>
  );
}

/* -------------------------------------------------------------------- row */

function Row({ doc, n, open, onToggle }: { doc: DocumentMeta; n: number; open: boolean; onToggle: () => void }) {
  const panelId = useId();
  return (
    <li className={styles.item} data-open={open || undefined}>
      <div className={styles.row}>
        <span className={styles.n}>{String(n).padStart(2, "0")}</span>
        <button type="button" className={styles.title} aria-expanded={open} aria-controls={panelId} onClick={onToggle}>
          <Glyph name="caret" size={11} className={styles.caret} />
          <span>
            {doc.title}
            {doc.superseded_by && (
              <span className={styles.superseded} title={doc.superseded_evidence ?? undefined}>
                Superseded by {doc.superseded_by}
              </span>
            )}
          </span>
        </button>
        <div className={styles.meta}>
          <span className={styles.kind}>
            <span className="sr">Type: </span>
            {sourceType(doc.source_type)}
          </span>
          <span className={styles.dept}>
            <span className="sr">Department: </span>
            {doc.department || <i>no department</i>}
          </span>
          <span className={styles.ref}>
            <span className="sr">Reference: </span>
            {doc.reference_no || <i>no reference</i>}
          </span>
          <span className={styles.issued}>
            <span className="sr">Issued: </span>
            {date(doc.issued_on)}
          </span>
          <span className={cx(styles.count, styles.right)}>
            {doc.n_chunks != null ? int(doc.n_chunks) : "—"}
            {doc.n_chunks != null ? <span className={styles.unit}> {doc.n_chunks === 1 ? "chunk" : "chunks"}</span> : <span className="sr"> chunk count not reported</span>}
          </span>
          <span className={styles.right}>
            {doc.url ? (
              <a href={doc.url} target="_blank" rel="noreferrer noopener" className={styles.out} aria-label={`${doc.title}: open on rbi.org.in in a new tab`}>
                rbi.org.in <Glyph name="out" size={10} />
              </a>
            ) : (
              <i>no link</i>
            )}
          </span>
        </div>
      </div>
      <div id={panelId} className={styles.panel} hidden={!open}>
        {open && <Chunks id={doc.id} expected={doc.n_chunks} />}
      </div>
    </li>
  );
}

/* ----------------------------------------------------------------- chunks */

function Chunks({ id, expected }: { id: string; expected: number | undefined }) {
  const [all, setAll] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const res = useResource((api, signal) => api.document(id, signal), `${id}\n${attempt}`);

  if (res.status === "loading") {
    return <p className={styles.chunksNote}>Loading {expected != null ? `${int(expected)} ` : ""}chunks</p>;
  }
  if (res.status === "error") {
    return (
      <div className={styles.chunksNote} role="alert">
        The chunks of this document could not be loaded ({res.error}).{" "}
        <button type="button" className={styles.inlineAction} onClick={() => setAttempt((n) => n + 1)}>
          Try again
        </button>
      </div>
    );
  }
  const chunks = [...(res.data.chunks ?? [])].sort((a, b) => a.ordinal - b.ordinal);
  if (!chunks.length) return <p className={styles.chunksNote}>This document has no chunks in the index.</p>;
  const shown = all ? chunks : chunks.slice(0, CHUNK_FOLD);

  return (
    <div className={styles.chunks}>
      <p className={styles.chunksHead}>
        <span>
          {int(chunks.length)} {chunks.length === 1 ? "chunk" : "chunks"}, in document order. This is the text the retriever sees.
        </span>
        <SpecimenTag />
      </p>
      <ol className={styles.chunkList}>
        {shown.map((c) => (
          <li key={c.id} className={styles.chunk}>
            <p className={styles.ordinal}>
              <b>{String(c.ordinal).padStart(3, "0")}</b>
              <span>{chunkRef(c.id)}</span>
            </p>
            <div className={styles.chunkBody}>
              {c.heading_path.length > 0 && (
                <ol className={styles.path} aria-label="Heading path">
                  {c.heading_path.map((h, i) => (
                    <li key={i}>{h}</li>
                  ))}
                </ol>
              )}
              <Passage text={c.text} className={styles.text} />
            </div>
          </li>
        ))}
      </ol>
      {chunks.length > CHUNK_FOLD && (
        <button type="button" className={styles.action} aria-expanded={all} onClick={() => setAll((v) => !v)}>
          {all ? `Show the first ${CHUNK_FOLD}` : `Show all ${int(chunks.length)} chunks`}
        </button>
      )}
    </div>
  );
}
