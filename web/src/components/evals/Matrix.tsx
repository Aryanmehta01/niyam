"use client";

import { useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { Glyph } from "@/components/system/Glyph";
import { CONFIG_LABEL, HEADLINE_PATH, bestGoldRank } from "@/lib/api/normalise";
import type { EvalQuestion, EvalRun, RetrievalConfig } from "@/lib/api/types";
import { cx, int } from "@/lib/format";
import { AbstainCell, RankCell } from "./Cells";
import cells from "./Cells.module.css";
import { DrillDown } from "./DrillDown";
import styles from "./Matrix.module.css";
import { UNANSWERABLE, abstainedOf, typeLabel } from "./shared";

interface Row {
  q: EvalQuestion;
  unanswerable: boolean;
  /** Best rank of a gold passage per configuration; null is a miss. */
  ranks: Partial<Record<RetrievalConfig, number | null>>;
  /** Ranks gained from the first step of the headline path to the last. Positive is an improvement. */
  delta: number | null;
}

type SortKey = "id" | "type" | "delta" | RetrievalConfig;

interface Sort {
  key: SortKey;
  dir: 1 | -1;
}

const SHORT: Record<RetrievalConfig, string> = { dense: "Dense", bm25: "BM25", hybrid: "Hybrid", hybrid_rerank: "+ rerank" };

function SortHead({ sort, k, label, onSort, children }: { sort: Sort; k: SortKey; label: string; onSort: (k: SortKey) => void; children: ReactNode }) {
  return (
    <button type="button" className={styles.sort} data-on={sort.key === k ? "" : undefined} onClick={() => onSort(k)} aria-label={`Sort by ${label}`}>
      <span className={styles.sortText}>{children}</span>
      <Glyph name="caret" size={10} className={cx(styles.sortGlyph, sort.key === k && sort.dir === -1 && styles.sortGlyphUp)} />
    </button>
  );
}

/** Questions by configurations. Sortable, filterable, and every row opens the full record for that question. */
export function Matrix({ run, configs, topK, open, onOpen }: { run: EvalRun; configs: RetrievalConfig[]; topK: number; open: string | null; onOpen: (id: string | null) => void }) {
  const [sort, setSort] = useState<Sort>({ key: "id", dir: 1 });
  const [type, setType] = useState<string | null>(null);
  const bodyRef = useRef<HTMLTableSectionElement>(null);

  const path = HEADLINE_PATH.filter((c) => configs.includes(c));
  const from = path[0];
  const to = path[path.length - 1];
  const hasDelta = from != null && to != null && from !== to;
  const missRank = topK + 1;

  const rows = useMemo<Row[]>(
    () =>
      run.per_question.map((q) => {
        const unanswerable = q.type === UNANSWERABLE;
        const ranks: Row["ranks"] = {};
        for (const c of configs) ranks[c] = bestGoldRank(q.per_config[c]?.ranks_of_gold);
        const a = from ? ranks[from] : undefined;
        const b = to ? ranks[to] : undefined;
        const delta = unanswerable || !hasDelta || a === undefined || b === undefined ? null : (a ?? missRank) - (b ?? missRank);
        return { q, unanswerable, ranks, delta };
      }),
    [run, configs, from, to, hasDelta, missRank],
  );

  const types = useMemo(() => {
    const counts = new Map<string, number>();
    for (const t of Object.keys(run.golden?.by_type ?? {})) counts.set(t, 0);
    for (const r of rows) counts.set(r.q.type, (counts.get(r.q.type) ?? 0) + 1);
    return [...counts].filter(([, n]) => n > 0);
  }, [run, rows]);

  const visible = useMemo(() => {
    const byId = (a: Row, b: Row) => a.q.id.localeCompare(b.q.id, undefined, { numeric: true });
    const list = type ? rows.filter((r) => r.q.type === type) : rows.slice();
    const key = sort.key;
    list.sort((a, b) => {
      if (key === "id") return sort.dir * byId(a, b);
      if (key === "type") return sort.dir * a.q.type.localeCompare(b.q.type) || byId(a, b);
      if (key === "delta") {
        // Rows with nothing to compare go last whichever way the column is sorted.
        if (a.delta == null || b.delta == null) return (a.delta == null ? 1 : 0) - (b.delta == null ? 1 : 0) || byId(a, b);
        return sort.dir * (Math.abs(b.delta) - Math.abs(a.delta)) || b.delta - a.delta || byId(a, b);
      }
      if (a.unanswerable !== b.unanswerable) return a.unanswerable ? 1 : -1;
      return sort.dir * ((a.ranks[key] ?? missRank) - (b.ranks[key] ?? missRank)) || byId(a, b);
    });
    return list;
  }, [rows, type, sort, missRank]);

  const misses = (c: RetrievalConfig) => visible.filter((r) => !r.unanswerable && r.ranks[c] == null).length;
  const answerable = visible.filter((r) => !r.unanswerable).length;

  const sortBy = (key: SortKey) => setSort((s) => (s.key === key ? { key, dir: s.dir === 1 ? -1 : 1 } : { key, dir: 1 }));
  const ariaSort = (key: SortKey) => (sort.key === key ? (sort.dir === 1 ? "ascending" : "descending") : "none");
  const onRowKey = (e: KeyboardEvent<HTMLButtonElement>, i: number) => {
    const n = e.key === "ArrowDown" ? i + 1 : e.key === "ArrowUp" ? i - 1 : e.key === "Home" ? 0 : e.key === "End" ? visible.length - 1 : -1;
    if (n < 0 || n >= visible.length || n === i) return;
    e.preventDefault();
    bodyRef.current?.querySelector<HTMLButtonElement>(`[data-row="${n}"]`)?.focus();
  };

  const openIndex = open ? visible.findIndex((r) => r.q.id === open) : -1;
  const openRow = open ? (visible[openIndex] ?? rows.find((r) => r.q.id === open) ?? null) : null;
  const step = (d: number) => {
    if (openIndex < 0 || !visible.length) return;
    const next = visible[(openIndex + d + visible.length) % visible.length];
    if (next) onOpen(next.q.id);
  };

  return (
    <div className={styles.matrix}>
      <div className={styles.tools}>
        <div className={styles.filters} role="group" aria-label="Filter by question type">
          <span className={styles.toolLabel}>Type</span>
          <button type="button" className={styles.chip} aria-pressed={type == null} onClick={() => setType(null)}>
            all <span>{int(rows.length)}</span>
          </button>
          {types.map(([t, n]) => (
            <button key={t} type="button" className={styles.chip} aria-pressed={type === t} onClick={() => setType(type === t ? null : t)}>
              {typeLabel(t)} <span>{int(n)}</span>
            </button>
          ))}
        </div>
        {hasDelta && (
          <button type="button" className={styles.chip} aria-pressed={sort.key === "delta"} onClick={() => setSort({ key: "delta", dir: 1 })}>
            biggest change first
          </button>
        )}
      </div>

      <div className={styles.legend} aria-hidden>
        <span className={styles.legendItem}>
          <RankCell rank={1} /> top
        </span>
        <span className={styles.legendItem}>
          <RankCell rank={5} />
        </span>
        <span className={styles.legendItem}>
          <RankCell rank={topK} /> last place
        </span>
        <span className={styles.legendItem}>
          <RankCell rank={null} /> not in the top {int(topK)}
        </span>
        <span className={styles.legendItem}>
          <i className={cells.flag} /> refused an answerable question
        </span>
        <span className={styles.legendItem}>unanswerable rows show whether it refused</span>
      </div>

      <div className={styles.scroller} tabIndex={0} role="region" aria-label="Per-question matrix, scrollable">
        <table className={styles.table}>
          <caption className="sr">
            Best rank of the gold passage for each question under each configuration. Unanswerable questions have no gold passage and show whether
            the system refused instead.
          </caption>
          <thead>
            <tr>
              <th scope="col" className={styles.idCol} aria-sort={ariaSort("id")}>
                <SortHead sort={sort} onSort={sortBy} k="id" label="question id">
                  Id
                </SortHead>
              </th>
              <th scope="col" className={styles.typeCol} aria-sort={ariaSort("type")}>
                <SortHead sort={sort} onSort={sortBy} k="type" label="question type">
                  Type
                </SortHead>
              </th>
              {configs.map((c) => (
                <th key={c} scope="col" className={styles.cfgCol} aria-sort={ariaSort(c)}>
                  <SortHead sort={sort} onSort={sortBy} k={c} label={`${CONFIG_LABEL[c]} rank`}>
                    {SHORT[c]}
                  </SortHead>
                  <span className={styles.missCount} data-zero={misses(c) === 0 ? "" : undefined}>
                    {int(misses(c))} miss<span className="sr"> of {int(answerable)} answerable in view</span>
                  </span>
                </th>
              ))}
              {hasDelta && from && to && (
                <th scope="col" className={styles.deltaCol} aria-sort={ariaSort("delta")}>
                  <SortHead sort={sort} onSort={sortBy} k="delta" label={`change in rank from ${CONFIG_LABEL[from]} to ${CONFIG_LABEL[to]}`}>
                    Change
                  </SortHead>
                  <span className={styles.missCount} data-zero="">
                    from {SHORT[from]}
                  </span>
                </th>
              )}
              <th scope="col" className={styles.qCol}>
                Question
              </th>
            </tr>
          </thead>
          <tbody ref={bodyRef}>
            {visible.map((r, i) => (
              <tr key={r.q.id} className={styles.row} data-open={r.q.id === open ? "" : undefined} onClick={() => onOpen(r.q.id)}>
                <th scope="row" className={styles.idCol}>
                  <button
                    type="button"
                    className={styles.open}
                    data-row={i}
                    onClick={(e) => {
                      e.stopPropagation();
                      onOpen(r.q.id);
                    }}
                    onKeyDown={(e) => onRowKey(e, i)}
                    aria-label={`${r.q.id}: open what was retrieved. ${r.q.question}`}
                  >
                    {r.q.id}
                  </button>
                </th>
                <td className={styles.typeCol}>
                  <span className={styles.type} data-un={r.unanswerable ? "" : undefined}>
                    {typeLabel(r.q.type)}
                  </span>
                </td>
                {configs.map((c) => {
                  const pc = r.q.per_config[c];
                  const abstained = abstainedOf(pc);
                  return (
                    <td key={c} className={styles.cfgCol}>
                      {!pc ? (
                        <AbstainCell abstained={null} />
                      ) : r.unanswerable ? (
                        <AbstainCell abstained={abstained} />
                      ) : (
                        <span className={styles.cellRow}>
                          <RankCell rank={r.ranks[c] ?? null} />
                          {abstained === true && (
                            <i className={cells.flag}>
                              <span className="sr">, and it refused to answer</span>
                            </i>
                          )}
                        </span>
                      )}
                    </td>
                  );
                })}
                {hasDelta && (
                  <td className={styles.deltaCol}>
                    {r.delta == null ? (
                      <span className={styles.none} aria-label="not applicable">
                        {"—"}
                      </span>
                    ) : r.delta === 0 ? (
                      <span className={styles.same}>
                        <Glyph name="dash" size={10} />
                        <span className="sr">no change</span>
                      </span>
                    ) : (
                      <span className={styles.delta} data-dir={r.delta > 0 ? "up" : "down"}>
                        <Glyph name={r.delta > 0 ? "up" : "down"} size={9} />
                        <span className="sr">{r.delta > 0 ? "up " : "down "}</span>
                        {Math.abs(r.delta)}
                      </span>
                    )}
                  </td>
                )}
                <td className={styles.qCol}>
                  <span className={styles.question}>{r.q.question}</span>
                </td>
              </tr>
            ))}
            {visible.length === 0 && (
              <tr>
                <td colSpan={configs.length + 4} className={styles.nothing}>
                  No questions of this type in the run.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <p className={styles.foot}>
        Showing {int(visible.length)} of {int(rows.length)} questions. A miss is counted as rank {int(missRank)} when measuring change. Arrow keys move
        between rows; Enter opens one.
      </p>

      {openRow && (
        <DrillDown
          run={run}
          configs={configs}
          question={openRow.q}
          topK={topK}
          position={openIndex >= 0 ? `${int(openIndex + 1)} of ${int(visible.length)}` : null}
          onClose={() => onOpen(null)}
          onPrev={() => step(-1)}
          onNext={() => step(1)}
        />
      )}
    </div>
  );
}
