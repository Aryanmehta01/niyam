"use client";

import gsap from "gsap";
import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { Guilloche, type GuillocheState } from "@/components/guilloche/Guilloche";
import { useApi } from "@/lib/api/context";
import { cx } from "@/lib/format";
import { useReducedMotion } from "@/lib/hooks/useReducedMotion";
import styles from "./Diagram.module.css";
import { DEFAULT_STAGE, EDGES, LAST_STEP, STATIONS, stage, type Models, type Stage, type StripId } from "./stages";

/** Seconds between steps of the sequence. A thread takes about one step to draw. */
const STEP = 0.34;

interface Flow {
  phase: "idle" | "running" | "done";
  step: number;
}

const IDLE: Flow = { phase: "idle", step: -1 };

/**
 * Plays a strip's sequence once when it scrolls into view, and again on demand. The component
 * only ever sets a step number: which plates are lit and which threads are drawn follows from
 * it in CSS, so with reduced motion (or before the sequence starts) nothing is hidden.
 */
function useFlow(ref: RefObject<HTMLElement | null>, last: number, reduced: boolean) {
  const [flow, setFlow] = useState<Flow>(IDLE);
  const [seen, setSeen] = useState(false);
  const [run, setRun] = useState(0);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const io = new IntersectionObserver(
      ([entry]) => {
        if (entry?.isIntersecting) {
          setSeen(true);
          io.disconnect();
        }
      },
      { rootMargin: "0px 0px -22% 0px", threshold: 0.05 },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [ref]);

  useEffect(() => {
    if (!seen || reduced) return;
    const ctx = gsap.context(() => {
      const tl = gsap.timeline({ delay: 0.2 });
      for (let i = 0; i <= last; i++) {
        tl.call(() => setFlow({ phase: i === last ? "done" : "running", step: i }), undefined, i * STEP);
      }
    });
    return () => ctx.revert();
  }, [seen, run, reduced, last]);

  const replay = () => {
    setFlow({ phase: "running", step: -1 });
    setRun((n) => n + 1);
  };

  return { flow, replay };
}

interface Thread {
  key: string;
  d: string;
  /** Where the thread lands, for the end mark. */
  x: number;
  y: number;
  strip: StripId;
  at: number;
  from: string;
  to: string;
  abstain: boolean;
}

function Detail({ s, models, headingId }: { s: Stage; models: Models; headingId?: string }) {
  return (
    <>
      <div className={styles.detailText}>
        <p className={styles.detailCode}>
          {s.code} · {s.strip === "ingest" ? "Ingestion" : "Query"}
        </p>
        <p className={styles.detailTitle} id={headingId}>
          {s.title}
        </p>
        {s.body(models).map((p, i) => (
          <p key={i} className={styles.detailBody}>
            {p}
          </p>
        ))}
      </div>
      <dl className={styles.facts}>
        {s.facts(models).map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
    </>
  );
}

/**
 * The architecture figure: two strips of engraved plates joined by threads. Plates are real
 * buttons laid out in CSS (a row on a desktop, a column on a phone, two columns on a tablet);
 * the threads are measured from wherever the plates ended up, so the figure re-flows freely.
 */
export function Diagram() {
  const { health } = useApi();
  const models = health?.models ?? null;
  const reduced = useReducedMotion();
  const bodyRef = useRef<HTMLDivElement>(null);
  const ingestRef = useRef<HTMLElement>(null);
  const queryRef = useRef<HTMLElement>(null);
  const [threads, setThreads] = useState<Thread[]>([]);
  const [box, setBox] = useState({ w: 0, h: 0 });
  const [selected, setSelected] = useState<string | null>(null);

  const ingest = useFlow(ingestRef, LAST_STEP.ingest, reduced);
  const query = useFlow(queryRef, LAST_STEP.query, reduced);
  const flows: Record<StripId, Flow> = { ingest: ingest.flow, query: query.flow };

  const reached = (strip: StripId, at: number) => {
    const f = flows[strip];
    return reduced || f.phase === "done" || (f.phase === "running" && f.step >= at);
  };

  // Lay the threads between the plates as they are placed right now.
  useLayoutEffect(() => {
    const body = bodyRef.current;
    if (!body) return;
    const measure = () => {
      const origin = body.getBoundingClientRect();
      const rect = (el: Element) => {
        const r = el.getBoundingClientRect();
        return { l: r.left - origin.left, r: r.right - origin.left, t: r.top - origin.top, b: r.bottom - origin.top };
      };
      const next: Thread[] = [];
      for (const e of EDGES) {
        const fromEl = body.querySelector<HTMLElement>(`[data-node="${e.from}"]`);
        const toEl = body.querySelector<HTMLElement>(`[data-node="${e.to}"]`);
        if (!fromEl || !toEl) continue;
        const a = rect(fromEl);
        const b = rect(toEl);
        let d: string;
        let x: number;
        let y: number;
        if (b.l >= a.r - 2) {
          // Side by side: leave the right edge, arrive at the left edge.
          const y1 = (a.t + a.b) / 2;
          const y2 = (b.t + b.b) / 2;
          const bend = (b.l - a.r) * 0.55;
          d = `M${a.r} ${y1}C${a.r + bend} ${y1} ${b.l - bend} ${y2} ${b.l} ${y2}`;
          x = b.l;
          y = y2;
        } else {
          // Stacked: leave the bottom of the station (below any open explanation), arrive at the top.
          const station = fromEl.closest<HTMLElement>("[data-station]");
          const y1 = station ? rect(station).b : a.b;
          const x1 = (a.l + a.r) / 2;
          const x2 = (b.l + b.r) / 2;
          const bend = (b.t - y1) * 0.55;
          d = `M${x1} ${y1}C${x1} ${y1 + bend} ${x2} ${b.t - bend} ${x2} ${b.t}`;
          x = x2;
          y = b.t;
        }
        next.push({ key: `${e.from}>${e.to}`, d, x, y, strip: e.strip, at: e.at, from: e.from, to: e.to, abstain: e.kind === "abstain" });
      }
      setThreads(next);
      setBox({ w: body.offsetWidth, h: body.offsetHeight });
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(body);
    void document.fonts?.ready.then(measure);
    return () => ro.disconnect();
  }, [selected]);

  const shown = selected ?? DEFAULT_STAGE;
  const q = query.flow;
  const rosette: GuillocheState = reduced || q.phase === "done" ? "settled" : q.phase === "idle" ? "idle" : q.step < 4 ? "retrieving" : "fused";

  const strip = (id: StripId) => (
    <ol className={cx(styles.track, styles[id])}>
      {STATIONS[id].map((ids) => (
        <li key={ids.join("+")} className={cx(styles.station, ids.length > 1 && styles.pair)} data-station>
          {ids.map((nodeId) => {
            const s = stage(nodeId);
            const open = selected === nodeId;
            return (
              <button
                key={nodeId}
                type="button"
                className={styles.node}
                data-node={nodeId}
                data-kind={s.kind}
                data-lit={reached(id, s.at) || undefined}
                data-on={open || undefined}
                data-default={(selected == null && nodeId === DEFAULT_STAGE) || undefined}
                aria-expanded={open}
                aria-controls={`how-detail-${nodeId}`}
                onClick={() => setSelected(open ? null : nodeId)}
              >
                <span className={styles.code}>{s.code}</span>
                <span className={styles.title}>{s.title}</span>
                <span className={styles.param}>{s.param(models)}</span>
              </button>
            );
          })}
          {ids.map((nodeId) => (
            <div key={nodeId} id={`how-detail-${nodeId}`} className={styles.inline} hidden={selected !== nodeId}>
              {selected === nodeId && <Detail s={stage(nodeId)} models={models} />}
            </div>
          ))}
        </li>
      ))}
    </ol>
  );

  return (
    <figure className={styles.diagram} aria-labelledby="how-fig-caption">
      <figcaption className={styles.caption}>
        <p className={styles.fig} id="how-fig-caption">
          <span>Fig. 1</span> The pipeline, as built. Ingestion runs once per corpus build; the query path runs on every question.
        </p>
        <p className={styles.hint}>Select any plate for what it does and the parameters it runs with.</p>
        <div className={styles.rosette}>
          <Guilloche seed={60508} state={rosette} />
          <button type="button" className={styles.replay} onClick={query.replay} disabled={q.phase === "running"}>
            Run the query again
          </button>
        </div>
      </figcaption>

      <div className={styles.body} ref={bodyRef} data-flow-ingest={ingest.flow.phase} data-flow-query={q.phase}>
        <svg className={styles.threads} width={box.w} height={box.h} aria-hidden focusable="false">
          {threads.map((t) => {
            const touches = selected != null && (t.from === selected || t.to === selected);
            return (
              <g key={t.key} data-abstain={t.abstain || undefined} data-on={touches || undefined} data-drawn={reached(t.strip, t.at) || undefined}>
                <path d={t.d} className={styles.rail} />
                <path d={t.d} className={styles.thread} pathLength={1} />
                <rect className={styles.end} x={t.x - 2.5} y={t.y - 2.5} width={5} height={5} transform={`rotate(45 ${t.x} ${t.y})`} />
              </g>
            );
          })}
        </svg>

        <section className={styles.strip} ref={ingestRef} aria-labelledby="how-strip-ingest">
          <h3 className={styles.stripHead} id="how-strip-ingest">
            <span className={styles.stripLetter}>A</span>
            <span className={styles.stripName}>Ingestion</span>
            <span className={styles.stripNote}>offline · once per corpus build</span>
          </h3>
          {strip("ingest")}
          <p className={styles.aside}>
            <code>uv run python -m niyam.ingest all</code>
            Crawl, parse, chunk, embed, load. Re-running it changes nothing unless a document changed.
          </p>
        </section>

        <section className={styles.strip} ref={queryRef} aria-labelledby="how-strip-query">
          <h3 className={styles.stripHead} id="how-strip-query">
            <span className={styles.stripLetter}>B</span>
            <span className={styles.stripName}>A query</span>
            <span className={styles.stripNote}>online · every question · config hybrid_rerank</span>
          </h3>
          {strip("query")}
        </section>
      </div>

      <section className={styles.panel} aria-label="Selected stage" aria-live="polite">
        <Detail s={stage(shown)} models={models} />
      </section>
    </figure>
  );
}
