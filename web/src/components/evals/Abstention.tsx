"use client";

import type { CSSProperties } from "react";
import { CONFIG_LABEL, METRICS, readCalibration, readMetric, type Calibration, type CalibrationPoint } from "@/lib/api/normalise";
import type { EvalRun, RetrievalConfig } from "@/lib/api/types";
import { cx, int, pct, ratio } from "@/lib/format";
import styles from "./Abstention.module.css";
import { plainNumbers, spread } from "./shared";
import { useInView, useWidth } from "./useInView";

const KEYS = ["abstention_precision", "abstention_recall", "false_abstention_rate"] as const;

function hatch(count: number, total: number): CSSProperties {
  const share = total > 0 ? count / total : 0;
  return { "--pitch": `${(2.4 + (1 - share) * 11).toFixed(2)}px`, "--ink": count === 0 ? "0" : "1" } as CSSProperties;
}

const SERIES: { key: keyof Pick<CalibrationPoint, "precision" | "recall" | "falseAbstention">; label: string; cls: string }[] = [
  { key: "precision", label: "precision", cls: "sPrecision" },
  { key: "recall", label: "recall", cls: "sRecall" },
  { key: "falseAbstention", label: "false abst.", cls: "sFalse" },
];

/** The threshold sweep: what refusing more readily buys in recall and costs in false abstentions. */
function CalibrationChart({ cal }: { cal: Calibration }) {
  const [wrapRef, width] = useWidth<HTMLDivElement>();
  const [figRef, seen] = useInView<HTMLElement>(0.3);
  const H = 250;
  const M = { l: 30, r: 104, t: 26, b: 26 };
  const plotW = Math.max(40, width - M.l - M.r);
  const plotH = H - M.t - M.b;
  const t0 = cal.points[0]?.threshold ?? 0;
  const t1 = cal.points[cal.points.length - 1]?.threshold ?? 1;
  const xOf = (t: number) => M.l + (t1 > t0 ? ((t - t0) / (t1 - t0)) * plotW : plotW / 2);
  const yOf = (v: number) => M.t + plotH * (1 - Math.max(0, Math.min(1, v)));

  const lines = SERIES.map((s) => {
    const pts = cal.points.filter((p) => p[s.key] != null).map((p) => ({ x: xOf(p.threshold), y: yOf(p[s.key] as number), v: p[s.key] as number }));
    return { ...s, pts, end: pts[pts.length - 1] ?? null };
  }).filter((s) => s.pts.length > 0);
  const labels = spread(
    lines.filter((l) => l.end).map((l) => ({ key: l.key, y: l.end?.y ?? 0 })),
    15,
    M.t + plotH + 4,
  );
  const labelY = new Map(labels.map((l) => [l.key, l.y]));
  const chosen = cal.chosen != null && cal.chosen >= t0 && cal.chosen <= t1 ? cal.chosen : null;
  const ticks = cal.points.length <= 10 ? cal.points.map((p) => p.threshold) : [t0, (t0 + t1) / 2, t1];

  return (
    <figure ref={figRef} className={styles.chart} data-in={seen ? "true" : "false"}>
      <div ref={wrapRef} className={styles.chartWrap} style={{ height: H }}>
        {width > 0 && (
          <>
            <svg width={width} height={H} viewBox={`0 0 ${width} ${H}`} className={styles.svg} aria-hidden focusable="false">
              {[0, 0.5, 1].map((g) => (
                <g key={g}>
                  <line className={cx(styles.grid, g !== 0.5 && styles.gridEdge)} x1={M.l} x2={M.l + plotW} y1={yOf(g)} y2={yOf(g)} />
                  <text className={styles.axis} x={M.l - 7} y={yOf(g) + 3.5} textAnchor="end">
                    {g === 0.5 ? ".5" : g}
                  </text>
                </g>
              ))}
              {ticks.map((t) => (
                <g key={t}>
                  <line className={styles.gridEdge} x1={xOf(t)} x2={xOf(t)} y1={M.t + plotH} y2={M.t + plotH + 4} />
                  <text className={styles.axis} x={xOf(t)} y={H - 6} textAnchor="middle">
                    {t.toFixed(2).replace(/^0/, "")}
                  </text>
                </g>
              ))}
              {chosen != null && (
                <g className={styles.chosen}>
                  <line x1={xOf(chosen)} x2={xOf(chosen)} y1={M.t - 6} y2={M.t + plotH} />
                  <text x={xOf(chosen) + 6} y={M.t - 12} textAnchor={xOf(chosen) > M.l + plotW * 0.7 ? "end" : "start"}>
                    chosen {chosen.toFixed(2)}
                  </text>
                </g>
              )}
              {lines.map((l, i) => (
                <g key={l.key} className={cx(styles.series, styles[l.cls])} style={{ "--d": `${i * 120}ms` } as CSSProperties}>
                  <path className={styles.line} pathLength={1} d={l.pts.map((p, j) => `${j ? "L" : "M"}${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join("")} />
                  {l.pts.map((p, j) =>
                    l.key === "recall" ? (
                      <circle key={j} className={styles.dot} cx={p.x} cy={p.y} r={2.6} />
                    ) : l.key === "precision" ? (
                      <rect key={j} className={styles.dot} x={p.x - 2.5} y={p.y - 2.5} width={5} height={5} />
                    ) : (
                      <path key={j} className={styles.dot} d={`M${p.x} ${p.y - 3.4}L${p.x + 3.4} ${p.y} ${p.x} ${p.y + 3.4} ${p.x - 3.4} ${p.y}z`} />
                    ),
                  )}
                  {l.end && <line className={styles.leader} x1={l.end.x + 5} y1={l.end.y} x2={M.l + plotW + 12} y2={labelY.get(l.key) ?? l.end.y} />}
                </g>
              ))}
            </svg>
            {lines.map((l) =>
              l.end ? (
                <span key={l.key} className={cx(styles.endLabel, styles[l.cls])} style={{ left: M.l + plotW + 16, top: labelY.get(l.key) ?? l.end.y }} aria-hidden>
                  {l.label} <b>{pct(l.end.v, 0)}%</b>
                </span>
              ) : null,
            )}
          </>
        )}
      </div>
      <figcaption className={styles.chartCaption}>
        <span>Fig. 2</span> The score gate&apos;s threshold, swept: below it the system refuses without asking the model. Every point is in the table below.
      </figcaption>
    </figure>
  );
}

export function Abstention({ run, configs }: { run: EvalRun; configs: RetrievalConfig[] }) {
  const scored = configs.filter((c) => run.configs[c]?.answers?.abstention != null);
  const cal = readCalibration(run);
  const defs = KEYS.map((k) => METRICS.find((m) => m.key === k)).filter((m) => m != null);
  const rule = run.calibration?.rule;
  const extras = [
    ["in sample", plainNumbers(run.calibration?.in_sample)] as const,
    ["cross-validated", plainNumbers(run.calibration?.cross_validated)] as const,
  ].filter(([, list]) => list.length > 0);

  return (
    <div className={styles.abstention}>
      {scored.length === 0 ? (
        <p className={styles.empty}>
          No answers were generated in this run, so abstention was not scored.
          {run.answers_skipped_reason ? ` Recorded reason: ${run.answers_skipped_reason}` : ""}
        </p>
      ) : (
        <div className={styles.cards} data-n={scored.length}>
          {scored.map((c) => {
            const ab = run.configs[c]?.answers?.abstention;
            if (!ab) return null;
            const counts = { tp: ab.tp ?? 0, fn: ab.fn ?? 0, fp: ab.fp ?? 0, tn: ab.tn ?? 0 };
            const total = counts.tp + counts.fn + counts.fp + counts.tn;
            return (
              <section key={c} className={styles.card} aria-label={`Abstention, ${CONFIG_LABEL[c]}`}>
                <header className={styles.cardHead}>
                  <span className={styles.cardCode}>{c}</span>
                  <h3 className={styles.cardName}>{CONFIG_LABEL[c]}</h3>
                </header>
                <dl className={styles.rates}>
                  {defs.map((d) => {
                    const m = readMetric(run.configs[c], d);
                    return (
                      <div key={d.key} data-lower={d.better === "lower" ? "" : undefined}>
                        <dt>{d.key === "false_abstention_rate" ? "False abst." : d.label.replace("Abstention ", "")}</dt>
                        <dd>
                          {m ? pct(m.value, 1) : "—"}
                          {m && <small>%</small>}
                        </dd>
                        <dd className={styles.rateCi}>{m && m.lo != null && m.hi != null ? `${pct(m.lo)} to ${pct(m.hi)}` : "no interval stored"}</dd>
                      </div>
                    );
                  })}
                </dl>
                <table className={styles.confusion}>
                  <caption className="sr">Confusion counts for {CONFIG_LABEL[c]}</caption>
                  <thead>
                    <tr>
                      <td />
                      <th scope="col">Refused</th>
                      <th scope="col">Answered</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <th scope="row">Unanswerable</th>
                      <td data-tone="ok" style={hatch(counts.tp, total)}>
                        <b>{int(counts.tp)}</b>
                        <small>tp · correct refusal</small>
                      </td>
                      <td data-tone="bad" style={hatch(counts.fn, total)}>
                        <b>{int(counts.fn)}</b>
                        <small>fn · answered anyway</small>
                      </td>
                    </tr>
                    <tr>
                      <th scope="row">Answerable</th>
                      <td data-tone="bad" style={hatch(counts.fp, total)}>
                        <b>{int(counts.fp)}</b>
                        <small>fp · false abstention</small>
                      </td>
                      <td data-tone="ok" style={hatch(counts.tn, total)}>
                        <b>{int(counts.tn)}</b>
                        <small>tn · correct answer</small>
                      </td>
                    </tr>
                  </tbody>
                </table>
                {ab.n_gated != null && <p className={styles.cardNote}>{int(ab.n_gated)} refused by the score threshold before the model was asked.</p>}
              </section>
            );
          })}
        </div>
      )}

      {cal ? (
        <div className={styles.calibration}>
          <p className={styles.calHead}>
            Threshold trade-off
            {cal.chosen != null && (
              <span>
                chosen <b>{ratio(cal.chosen, 2)}</b>
              </span>
            )}
          </p>
          {typeof rule === "string" && rule && <p className={styles.calRule}>Rule recorded in the run: {rule}.</p>}
          <CalibrationChart cal={cal} />
          <div className={styles.calScroll} tabIndex={0} role="region" aria-label="Threshold sweep, scrollable">
            <table className={styles.calTable}>
              <caption className="sr">Abstention precision, recall and false-abstention rate at each threshold</caption>
              <thead>
                <tr>
                  <th scope="col">Threshold</th>
                  <th scope="col">Precision</th>
                  <th scope="col">Recall</th>
                  <th scope="col">False abst.</th>
                </tr>
              </thead>
              <tbody>
                {cal.points.map((p) => {
                  const on = cal.chosen != null && Math.abs(p.threshold - cal.chosen) < 1e-9;
                  return (
                    <tr key={p.threshold} data-on={on ? "" : undefined}>
                      <th scope="row">
                        {ratio(p.threshold, 2)}
                        {on && <span className={styles.chosenTag}>chosen</span>}
                      </th>
                      <td>{pct(p.precision)}</td>
                      <td>{pct(p.recall)}</td>
                      <td>{pct(p.falseAbstention)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {extras.map(([name, list]) => (
            <p key={name} className={styles.calRule}>
              At the chosen threshold, {name}: {list.map(([k, v]) => `${k.replace(/_/g, " ")} ${ratio(v)}`).join(" · ")}.
            </p>
          ))}
        </div>
      ) : (
        <p className={styles.empty}>This run stores no threshold sweep, so the trade-off curve is not drawn.</p>
      )}
    </div>
  );
}
