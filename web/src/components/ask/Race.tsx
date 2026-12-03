"use client";

import gsap from "gsap";
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { Glyph } from "@/components/system/Glyph";
import { Seal } from "@/components/system/Seal";
import type { HitLite, RetrievalConfig, StageName } from "@/lib/api/types";
import { STAGE_NAMES } from "@/lib/api/types";
import { chunkRef, cx, ms, score as fmtScore } from "@/lib/format";
import styles from "./Race.module.css";
import { STAGES_FOR, type StageData } from "./useAsk";

const ROWS = 10;

const STAGE_META: Record<StageName, { title: string; sub: string; verb: string }> = {
  bm25: { title: "BM25", sub: "lexical", verb: "Matched on terms" },
  dense: { title: "Dense", sub: "embedding", verb: "Matched on meaning" },
  fused: { title: "Fused", sub: "RRF, k = 60", verb: "Reciprocal rank fusion" },
  reranked: { title: "Reranked", sub: "cross-encoder", verb: "Re-scored against the question" },
};

interface Props {
  run: number;
  config: RetrievalConfig;
  stages: Partial<Record<StageName, StageData>>;
  /** Stages released to the figure so far, in arrival order. */
  shown: StageName[];
  contextIds: number[];
  contextShown: boolean;
  citedIds: ReadonlySet<number>;
  /** False when the system abstained: the passages were retrieved but no answer was built on them. */
  answered: boolean;
  active: number | null;
  pinned: number | null;
  reduced: boolean;
  busy: boolean;
  onHover: (chunk: number | null) => void;
  onSelect: (chunk: number) => void;
}

interface Thread {
  key: string;
  d: string;
  chunk: number;
  /** Stage on the right-hand end: the thread is drawn when that stage is revealed. */
  into: StageName;
  skip: boolean;
}

function tail(path: string[]): string {
  return path[path.length - 1] ?? "";
}

/**
 * The retrieval race. One ruled lane per stage that ran; every slip is a real retrieved chunk.
 * Slips for the same chunk are joined by a thread from lane to lane, so the figure reads as a
 * bump chart: where each arm ranked a passage, where fusion put it, and what the reranker did.
 */
export function Race({ run, config, stages, shown, contextIds, contextShown, citedIds, answered, active, pinned, reduced, busy, onHover, onSelect }: Props) {
  const bodyRef = useRef<HTMLDivElement>(null);
  const animated = useRef<{ run: number; stages: Set<StageName>; stamped: boolean }>({ run: -1, stages: new Set(), stamped: false });
  const [threads, setThreads] = useState<Thread[]>([]);
  const [box, setBox] = useState({ w: 0, h: 0 });

  const lanes = useMemo(
    () => STAGE_NAMES.filter((s) => STAGES_FOR[config].includes(s) || stages[s] != null),
    [config, stages],
  );
  const finalLane = lanes[lanes.length - 1];
  const context = useMemo(() => new Set(contextIds), [contextIds]);

  const rankIn = useMemo(() => {
    const m = new Map<string, number>();
    for (const s of STAGE_NAMES) for (const h of stages[s]?.hits ?? []) m.set(`${s}:${h.chunk_id}`, h.rank);
    return m;
  }, [stages]);

  /** Rows of a lane: the top ten, and in the last lane any context chunk that ranked below them. */
  const rowsOf = (stage: StageName): { hit: HitLite; below: boolean }[] => {
    if (!shown.includes(stage)) return [];
    const hits = [...(stages[stage]?.hits ?? [])].sort((a, b) => a.rank - b.rank);
    const top = hits.slice(0, ROWS).map((hit) => ({ hit, below: false }));
    if (stage !== finalLane || !contextShown || !answered) return top;
    const extra = hits.slice(ROWS).filter((h) => context.has(h.chunk_id));
    return [...top, ...extra.map((hit) => ({ hit, below: true }))];
  };

  const focus = active ?? pinned;
  const focusInFigure = focus != null && STAGE_NAMES.some((s) => rankIn.has(`${s}:${focus}`));

  // Measure slips (offset* ignores transforms, so this is safe mid-animation) and lay the threads.
  useLayoutEffect(() => {
    const body = bodyRef.current;
    if (!body) return;
    const measure = () => {
      const slips = new Map<string, HTMLElement>();
      body.querySelectorAll<HTMLElement>("[data-slip]").forEach((el) => slips.set(el.dataset.slip as string, el));
      const next: Thread[] = [];
      const visible = lanes.filter((s) => shown.includes(s));
      for (let i = 1; i < visible.length; i++) {
        const into = visible[i] as StageName;
        const prev = visible[i - 1] as StageName;
        const before = visible[i - 2];
        slips.forEach((to, key) => {
          if (!key.startsWith(`${into}:`)) return;
          const chunk = Number(key.slice(into.length + 1));
          const near = slips.get(`${prev}:${chunk}`);
          // BM25 sits one lane further from "fused" than dense does: bridge it when dense has no slip.
          const far = !near && into === "fused" && before ? slips.get(`${before}:${chunk}`) : undefined;
          const from = near ?? far;
          if (!from) return;
          const x1 = from.offsetLeft + from.offsetWidth;
          const y1 = from.offsetTop + from.offsetHeight / 2;
          const x2 = to.offsetLeft;
          const y2 = to.offsetTop + to.offsetHeight / 2;
          const bend = Math.min(60, (x2 - x1) * 0.5);
          next.push({
            key: `${prev}>${key}`,
            chunk,
            into,
            skip: !near,
            d: `M${x1} ${y1}C${x1 + bend} ${y1} ${x2 - bend} ${y2} ${x2} ${y2}`,
          });
        });
      }
      setThreads(next);
      setBox({ w: body.clientWidth, h: body.clientHeight });
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(body);
    return () => ro.disconnect();
  }, [lanes, shown, contextShown, stages]);

  // Choreography: each lane is animated once, when it is first revealed.
  useLayoutEffect(() => {
    const body = bodyRef.current;
    if (!body) return;
    const memo = animated.current;
    if (memo.run !== run) animated.current = { run, stages: new Set(), stamped: false };
    const done = animated.current;
    const fresh = shown.filter((s) => !done.stages.has(s));
    const stampNow = contextShown && !done.stamped;
    fresh.forEach((s) => done.stages.add(s));
    if (stampNow) done.stamped = true;
    if (reduced || (!fresh.length && !stampNow)) return;

    const ctx = gsap.context(() => {
      for (const stage of fresh) {
        const slips = gsap.utils.toArray<HTMLElement>(`[data-lane="${stage}"] [data-slip]`, body);
        if (!slips.length) continue;
        const sources = stage === "fused" ? ["dense", "bm25"] : stage === "reranked" ? ["fused"] : [];
        if (!sources.length) {
          // An arm arriving: slips are dealt down the lane.
          gsap.from(slips, { y: -18, opacity: 0, duration: 0.5, ease: "power3.out", stagger: 0.04, clearProps: "transform,opacity" });
          continue;
        }
        // Fusion and reranking: each slip leaves the place it held in the lane before and travels to
        // its new rank (FLIP). Across first, then down or up, so the reordering can be followed.
        slips.forEach((el, i) => {
          const chunk = (el.dataset.slip as string).split(":")[1];
          let from: HTMLElement | null = null;
          for (const src of sources) {
            const cand = body.querySelector<HTMLElement>(`[data-slip="${src}:${chunk}"]`);
            if (cand && (!from || cand.offsetTop < from.offsetTop)) from = cand;
          }
          if (!from) {
            gsap.from(el, { opacity: 0, x: -24, duration: 0.5, delay: 0.25 + i * 0.03, ease: "power3.out", clearProps: "transform,opacity" });
            return;
          }
          const dx = from.offsetLeft - el.offsetLeft;
          const dy = from.offsetTop - el.offsetTop;
          const tl = gsap.timeline({ delay: i * 0.03 });
          tl.fromTo(el, { x: dx, y: dy, opacity: 0.2 }, { x: 0, opacity: 1, duration: 0.55, ease: "power3.inOut" });
          tl.to(el, { y: 0, duration: 0.5 + Math.min(0.5, Math.abs(dy) / 500), ease: "power3.inOut", clearProps: "transform,opacity" }, stage === "reranked" ? ">+0.12" : ">-0.25");
        });
        const late = gsap.utils.toArray<HTMLElement>(`[data-lane="${stage}"] [data-late]`, body);
        if (late.length) gsap.from(late, { opacity: 0, duration: 0.4, delay: 1.25, stagger: 0.03, clearProps: "opacity" });
      }
      const stamps = stampNow ? gsap.utils.toArray<HTMLElement>("[data-stamp]", body) : [];
      if (stamps.length) {
        gsap.from(stamps, {
          scale: 2.1,
          opacity: 0,
          rotate: 18,
          duration: 0.32,
          ease: "power4.in",
          stagger: 0.07,
          clearProps: "all",
        });
      }
    }, body);
    return () => ctx.revert();
  }, [run, shown, contextShown, reduced]);

  const hasArms = lanes.includes("bm25") && lanes.includes("dense");

  return (
    <figure className={styles.race} data-lanes={lanes.length} aria-label="Retrieval pipeline for this question">
      <div className={styles.scroller}>
        <div className={styles.body} ref={bodyRef} style={{ ["--lanes" as string]: lanes.length }}>
          <svg className={styles.threads} width={box.w} height={box.h} aria-hidden focusable="false">
            {threads.map((t) => {
              const on = focus === t.chunk;
              return (
                <path
                  key={`${run}:${t.key}`}
                  d={t.d}
                  pathLength={1}
                  className={cx(styles.thread, t.skip && styles.threadSkip, context.has(t.chunk) && contextShown && styles.threadCtx, on && styles.threadOn)}
                  data-into={t.into}
                />
              );
            })}
          </svg>

          {lanes.map((stage) => {
            const meta = STAGE_META[stage];
            const data = stages[stage];
            const revealed = shown.includes(stage);
            const rows = rowsOf(stage);
            const isFinal = stage === finalLane;
            const max = Math.max(...rows.slice(0, ROWS).map((r) => r.hit.score), Number.NEGATIVE_INFINITY);
            const min = Math.min(...rows.slice(0, ROWS).map((r) => r.hit.score), Number.POSITIVE_INFINITY);
            const empty = Math.max(0, ROWS - rows.length);
            return (
              <section key={stage} className={cx(styles.lane, isFinal && styles.final)} data-lane={stage} data-revealed={revealed} aria-label={`${meta.title}: ${meta.verb}`}>
                <header className={styles.head}>
                  <h3 className={styles.title}>{meta.title}</h3>
                  <p className={styles.sub}>
                    <span>{meta.sub}</span>
                    <span className={styles.ms}>{revealed && data ? ms(data.ms) : busy ? "…" : "—"}</span>
                  </p>
                </header>
                <ol className={styles.rows}>
                  {rows.map(({ hit, below }, i) => {
                    const inCtx = contextShown && answered && context.has(hit.chunk_id);
                    const prevRank = stage === "reranked" ? rankIn.get(`fused:${hit.chunk_id}`) : undefined;
                    const delta = prevRank != null ? prevRank - hit.rank : null;
                    const on = focus === hit.chunk_id;
                    const width = max > min ? 12 + 88 * ((hit.score - min) / (max - min)) : 100;
                    const b = rankIn.get(`bm25:${hit.chunk_id}`);
                    const d = rankIn.get(`dense:${hit.chunk_id}`);
                    return (
                      <li key={hit.chunk_id} className={cx(styles.row, below && i === ROWS && styles.gapRow)}>
                        <button
                          type="button"
                          className={styles.slip}
                          data-slip={`${stage}:${hit.chunk_id}`}
                          data-on={on || undefined}
                          data-dim={(focusInFigure && !on) || (isFinal && contextShown && answered && !inCtx && !focusInFigure) || undefined}
                          data-ctx={(isFinal && inCtx) || undefined}
                          data-pinned={pinned === hit.chunk_id || undefined}
                          aria-pressed={pinned === hit.chunk_id}
                          onClick={() => onSelect(hit.chunk_id)}
                          onPointerEnter={(e) => e.pointerType === "mouse" && onHover(hit.chunk_id)}
                          onPointerLeave={(e) => e.pointerType === "mouse" && onHover(null)}
                          onFocus={() => onHover(hit.chunk_id)}
                          onBlur={() => onHover(null)}
                        >
                          <span className={styles.rank}>{String(hit.rank).padStart(2, "0")}</span>
                          <span className={styles.text}>
                            <span className={styles.sec}>{tail(hit.heading_path) || hit.title}</span>
                            <span className={styles.doc}>
                              {stage === "fused" && hasArms ? (
                                <>
                                  <span className={styles.from}>
                                    BM25 {b != null ? `#${b}` : "–"} · dense {d != null ? `#${d}` : "–"}
                                  </span>
                                </>
                              ) : (
                                hit.title
                              )}
                            </span>
                          </span>
                          <span className={styles.nums}>
                            <span className={styles.score}>{fmtScore(hit.score)}</span>
                            {delta != null && (
                              <span className={styles.delta} data-dir={delta > 0 ? "up" : delta < 0 ? "down" : "same"} data-late>
                                {delta === 0 ? <Glyph name="dash" size={9} /> : <Glyph name={delta > 0 ? "up" : "down"} size={8} />}
                                {delta !== 0 && Math.abs(delta)}
                              </span>
                            )}
                          </span>
                          <span className={styles.bar} style={{ width: `${width}%` }} aria-hidden />
                          {isFinal && inCtx && (
                            <span className={styles.stamp} data-stamp>
                              <Seal ring="In context" word={citedIds.has(hit.chunk_id) ? "Cited" : "Read"} tone={citedIds.has(hit.chunk_id) ? "verify" : "seal"} size={38} />
                            </span>
                          )}
                          <span className="sr">
                            {`${meta.title} rank ${hit.rank}, ${hit.title}, ${hit.heading_path.join(", ")}, score ${fmtScore(hit.score)}, chunk ${chunkRef(hit.chunk_id)}`}
                            {delta != null && delta !== 0 ? `, moved ${delta > 0 ? "up" : "down"} ${Math.abs(delta)}` : ""}
                            {isFinal && inCtx ? ", given to the model" : ""}
                          </span>
                        </button>
                      </li>
                    );
                  })}
                  {Array.from({ length: empty }, (_, i) => (
                    <li key={`e${i}`} className={cx(styles.row, styles.blank)} aria-hidden>
                      <span className={styles.rank}>{String(rows.length + i + 1).padStart(2, "0")}</span>
                    </li>
                  ))}
                </ol>
                <p className={styles.foot}>
                  {revealed && data ? `${Math.min(ROWS, data.hits.length)} of ${data.hits.length} shown` : meta.verb}
                </p>
              </section>
            );
          })}
        </div>
      </div>
    </figure>
  );
}
