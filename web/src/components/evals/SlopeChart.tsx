"use client";

import type { CSSProperties } from "react";
import { CONFIG_LABEL, HEADLINE_PATH, readMetric, type Metric, type MetricDef } from "@/lib/api/normalise";
import type { EvalRun, RetrievalConfig } from "@/lib/api/types";
import { cx } from "@/lib/format";
import { fmtMetric, spread, unitOf } from "./shared";
import styles from "./SlopeChart.module.css";
import { useInView, useWidth } from "./useInView";

interface Props {
  run: EvalRun;
  configs: RetrievalConfig[];
  metrics: MetricDef[];
  def: MetricDef;
  onMetric: (key: string) => void;
  active: RetrievalConfig;
  onActive: (c: RetrievalConfig) => void;
}

const SHORT: Record<RetrievalConfig, string> = { dense: "Dense", bm25: "BM25", hybrid: "Hybrid", hybrid_rerank: "+ rerank" };
const GRID = [0, 0.25, 0.5, 0.75, 1];

interface Pt {
  c: RetrievalConfig;
  x: number;
  y: number;
  m: Metric;
}

/**
 * Slope chart of every retrieval metric along the headline path, drawn at its real pixel size.
 * BM25 is not a step on the way to the full pipeline, so it stands apart on the left as a side arm
 * and is joined to the hybrid (which it feeds) by a broken line for the chosen metric only.
 */
export function SlopeChart({ run, configs, metrics, def, onMetric, active, onActive }: Props) {
  const [wrapRef, width] = useWidth<HTMLDivElement>();
  const [figRef, seen] = useInView<HTMLElement>(0.25);

  const path = HEADLINE_PATH.filter((c) => configs.includes(c));
  const side = configs.filter((c) => !path.includes(c));
  const compact = width > 0 && width < 560;
  const M = { l: compact ? 30 : 44, r: compact ? 84 : 128, t: 58, b: 22 };
  const H = compact ? 370 : Math.max(400, Math.min(540, Math.round(width * 0.6)));
  const plotW = Math.max(40, width - M.l - M.r);
  const plotH = H - M.t - M.b;
  const step = compact ? 3.5 : 6;
  const reach = ((metrics.length - 1) / 2) * step;

  const xs = new Map<RetrievalConfig, number>();
  const lead = reach + 6;
  const pathStart = side.length ? plotW * (compact ? 0.3 : 0.25) : lead;
  side.forEach((c, i) => xs.set(c, M.l + lead + i * 24));
  path.forEach((c, i) => {
    const t = path.length > 1 ? i / (path.length - 1) : 0.5;
    xs.set(c, M.l + pathStart + (plotW - reach - 4 - pathStart) * t);
  });
  const xOf = (c: RetrievalConfig) => xs.get(c) ?? M.l;
  const yOf = (v: number) => M.t + plotH * (1 - Math.max(0, Math.min(1, v)));
  const dodge = (i: number) => (i - (metrics.length - 1) / 2) * step;

  const series = metrics.map((m, i) => {
    const at = (c: RetrievalConfig): Pt | null => {
      const val = readMetric(run.configs[c], m);
      return val ? { c, x: xOf(c) + dodge(i), y: yOf(val.value), m: val } : null;
    };
    const main = path.map(at).filter((p): p is Pt => p != null);
    const arm = side.map(at).filter((p): p is Pt => p != null);
    return { def: m, i, main, arm, end: main[main.length - 1] ?? null };
  });

  // Labels at the line ends, pushed apart so none overprints another.
  const gap = compact ? 15 : 17;
  const labels = spread(
    series.filter((s) => s.end != null).map((s) => ({ key: s.def.key, y: (s.end as Pt).y })),
    gap,
    M.t + plotH + 4,
  );
  const labelY = new Map(labels.map((l) => [l.key, l.y]));
  const lastX = path.length ? xOf(path[path.length - 1] as RetrievalConfig) : M.l;
  const labelX = lastX + reach + (compact ? 12 : 18);
  const joinTo = path.includes("hybrid") ? "hybrid" : path[1];

  const line = (pts: Pt[]) => pts.map((p, i) => `${i ? "L" : "M"}${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join("");

  return (
    <figure ref={figRef} className={styles.figure} data-in={seen ? "true" : "false"}>
      <figcaption className={styles.caption}>
        <span>Fig. 1</span> Every retrieval metric across the configurations, with 95% intervals. {def.label} is drawn heavy.
      </figcaption>

      <div ref={wrapRef} className={styles.wrap} style={{ height: H }}>
        {width > 0 && (
          <>
            <svg className={styles.svg} width={width} height={H} viewBox={`0 0 ${width} ${H}`} aria-hidden focusable="false">
              {GRID.map((g) => (
                <g key={g}>
                  <line className={cx(styles.grid, (g === 0 || g === 1) && styles.gridEdge)} x1={M.l} x2={M.l + plotW} y1={yOf(g)} y2={yOf(g)} />
                  <text className={styles.axis} x={M.l - 8} y={yOf(g) + 3.5} textAnchor="end">
                    {g === 0 ? "0" : g === 1 ? "1" : g.toFixed(2).slice(1)}
                  </text>
                </g>
              ))}

              {configs.map((c) => (
                <line
                  key={c}
                  className={cx(styles.column, side.includes(c) && styles.columnSide, c === active && styles.columnOn)}
                  x1={xOf(c)}
                  x2={xOf(c)}
                  y1={M.t - 8}
                  y2={M.t + plotH}
                />
              ))}

              {series.map((s) => {
                const on = s.def.key === def.key;
                const join = on && joinTo ? s.main.find((p) => p.c === joinTo) : undefined;
                return (
                  <g key={s.def.key} className={cx(styles.series, on && styles.seriesOn)} style={{ "--d": `${s.i * 70}ms` } as CSSProperties}>
                    {join && s.arm.map((p) => <line key={p.c} className={styles.arm} x1={p.x} y1={p.y} x2={join.x} y2={join.y} />)}
                    {s.main.length > 1 && <path className={styles.line} d={line(s.main)} pathLength={1} />}
                    {s.end && (
                      <line className={styles.leader} x1={s.end.x + 4} y1={s.end.y} x2={labelX - 4} y2={labelY.get(s.def.key) ?? s.end.y} />
                    )}
                    {[...s.arm, ...s.main].map((p) => {
                      const cap = on ? 4 : 2;
                      return (
                        <g key={p.c} className={styles.mark}>
                          {p.m.lo != null && p.m.hi != null && (
                            <path
                              className={styles.whisker}
                              d={`M${p.x - cap} ${yOf(p.m.hi)}h${cap * 2}M${p.x} ${yOf(p.m.hi)}V${yOf(p.m.lo)}M${p.x - cap} ${yOf(p.m.lo)}h${cap * 2}`}
                            />
                          )}
                          <rect className={styles.point} x={p.x - (on ? 3 : 1.5)} y={p.y - (on ? 3 : 1.5)} width={on ? 6 : 3} height={on ? 6 : 3} />
                        </g>
                      );
                    })}
                  </g>
                );
              })}

              {/* The chosen metric's values, printed at the points. Drawn last so nothing crosses them. */}
              {series
                .filter((s) => s.def.key === def.key)
                .flatMap((s) =>
                  [...s.arm, ...s.main].map((p) => (
                    <text key={p.c} className={styles.value} x={p.x + 8} y={p.y - 7}>
                      {fmtMetric(def, p.m.value)}
                    </text>
                  )),
                )}

              {configs.map((c, i) => {
                const x = xOf(c);
                const prev = configs[i - 1];
                const next = configs[i + 1];
                const x0 = prev ? (xOf(prev) + x) / 2 : M.l;
                const x1 = next ? (x + xOf(next)) / 2 : M.l + plotW;
                return (
                  <rect key={c} className={styles.hit} x={Math.min(x0, x1)} y={M.t - 8} width={Math.abs(x1 - x0)} height={plotH + 8} onMouseEnter={() => onActive(c)} onClick={() => onActive(c)} />
                );
              })}
            </svg>

            {configs.map((c) => (
              <button
                key={c}
                type="button"
                className={cx(styles.head, side.includes(c) && styles.headSide)}
                style={{ left: xOf(c) }}
                aria-pressed={c === active}
                onClick={() => onActive(c)}
                onFocus={() => onActive(c)}
              >
                <span className={styles.headName}>{compact ? SHORT[c] : CONFIG_LABEL[c]}</span>
                <span className={styles.headSub}>{side.includes(c) ? "side arm" : `step ${path.indexOf(c) + 1}`}</span>
                <span className="sr">: read this configuration&apos;s values</span>
              </button>
            ))}

            {series.map((s) =>
              s.end ? (
                <button
                  key={s.def.key}
                  type="button"
                  className={styles.label}
                  style={{ left: labelX, top: labelY.get(s.def.key) ?? s.end.y }}
                  aria-pressed={s.def.key === def.key}
                  onClick={() => onMetric(s.def.key)}
                >
                  <span className={styles.labelName}>{s.def.short}</span>
                  <span className={styles.labelValue}>
                    {fmtMetric(s.def, s.end.m.value)}
                    {unitOf(s.def)}
                  </span>
                  <span className="sr">: draw this metric</span>
                </button>
              ) : null,
            )}
          </>
        )}
      </div>

      {/* A table ignores the clipping that hides text visually, so its wrapper carries it. */}
      <div className="sr">
        <table>
        <caption>Retrieval metrics by configuration, with 95% confidence intervals</caption>
        <thead>
          <tr>
            <th scope="col">Metric</th>
            {configs.map((c) => (
              <th key={c} scope="col">
                {CONFIG_LABEL[c]}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {metrics.map((m) => (
            <tr key={m.key}>
              <th scope="row">{m.label}</th>
              {configs.map((c) => {
                const v = readMetric(run.configs[c], m);
                return (
                  <td key={c}>
                    {v ? `${fmtMetric(m, v.value)}${unitOf(m)}${v.lo != null && v.hi != null ? `, interval ${fmtMetric(m, v.lo)} to ${fmtMetric(m, v.hi)}` : ""}` : "no value"}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
        </table>
      </div>
    </figure>
  );
}
