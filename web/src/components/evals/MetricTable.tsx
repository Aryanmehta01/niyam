"use client";

import { Fragment } from "react";
import { CONFIG_LABEL, METRICS, readMetric, type Metric, type MetricDef, type MetricGroup } from "@/lib/api/normalise";
import type { EvalRun, RetrievalConfig } from "@/lib/api/types";
import { cx } from "@/lib/format";
import { Interval } from "./Interval";
import styles from "./MetricTable.module.css";
import { fmtMetric, niceCeil, scaleOf } from "./shared";

const GROUPS: { key: MetricGroup; title: string; note: string }[] = [
  { key: "retrieval", title: "Retrieval", note: "answerable questions only" },
  { key: "answers", title: "Answers", note: "only for configurations an answer was generated for" },
  { key: "latency_ms", title: "Latency", note: "retrieval pipeline, no interval" },
];

/** Why a cell is empty. An absent number is never printed as zero. */
function reason(run: EvalRun, cfg: RetrievalConfig, def: MetricDef): string {
  const c = run.configs[cfg];
  if (def.group === "answers") {
    if (!c?.answers) return run.mode === "retrieval_only" ? (run.answers_skipped_reason ?? "retrieval-only run") : "no answers generated";
    if (def.key === "answer_correctness" || def.key === "faithfulness") return run.judge_skipped_reason ?? "not judged";
    return "no data";
  }
  if (def.group === "latency_ms") return "not timed";
  return "no data";
}

export function MetricTable({ run, configs, selected, onMetric }: { run: EvalRun; configs: RetrievalConfig[]; selected: string | null; onMetric: (k: string) => void }) {
  const latencyMax = niceCeil(
    Math.max(0, ...configs.flatMap((c) => METRICS.filter((m) => m.group === "latency_ms").map((m) => readMetric(run.configs[c], m)?.value ?? 0))),
  );

  return (
    <div className={styles.scroller} tabIndex={0} role="region" aria-label="Metrics by configuration, scrollable">
      <table className={styles.table}>
        <caption className="sr">Every metric for every configuration in this run, with 95% confidence intervals where they exist</caption>
        <thead>
          <tr>
            <th scope="col" className={styles.corner}>
              Metric
            </th>
            {configs.map((c) => (
              <th key={c} scope="col" className={styles.colHead}>
                <span className={styles.colCode}>{c}</span>
                <span className={styles.colName}>{CONFIG_LABEL[c]}</span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {GROUPS.map((g) => {
            const defs = METRICS.filter((m) => m.group === g.key);
            return (
              <Fragment key={g.key}>
                <tr className={styles.groupRow}>
                  <th scope="colgroup" colSpan={configs.length + 1}>
                    <span className={styles.groupTitle}>{g.title}</span>
                    <span className={styles.groupNote}>{g.note}</span>
                  </th>
                </tr>
                {defs.map((def) => {
                  const cells: (Metric | null)[] = configs.map((c) => readMetric(run.configs[c], def));
                  const values = cells.filter((m): m is Metric => m != null).map((m) => m.value);
                  const best = values.length ? (def.better === "higher" ? Math.max(...values) : Math.min(...values)) : null;
                  // A row where every configuration ties has no best.
                  const marks = best != null && values.length > 1 && values.some((v) => v !== best);
                  const on = def.key === selected;
                  return (
                    <tr key={def.key} className={cx(styles.row, on && styles.rowOn)}>
                      <th scope="row" className={styles.rowHead}>
                        {def.group === "retrieval" ? (
                          <button type="button" className={styles.metricButton} aria-pressed={on} onClick={() => onMetric(def.key)} title="Draw this metric in the chart above">
                            {def.label}
                          </button>
                        ) : (
                          <span className={styles.metricName}>{def.label}</span>
                        )}
                        <span className={styles.metricMeta}>
                          {scaleOf(def)} · {def.better === "higher" ? "higher is better" : "lower is better"}
                        </span>
                        <span className={styles.metricNote}>{def.note}</span>
                      </th>
                      {cells.map((m, i) => {
                        const c = configs[i] as RetrievalConfig;
                        if (!m) {
                          return (
                            <td key={c} className={cx(styles.cell, styles.empty)}>
                              <span aria-hidden>{"—"}</span>
                              <span className={styles.why}>{reason(run, c, def)}</span>
                            </td>
                          );
                        }
                        const isBest = marks && m.value === best;
                        return (
                          <td key={c} className={cx(styles.cell, isBest && styles.best)}>
                            <span className={styles.value}>
                              {isBest && (
                                <>
                                  <svg className={styles.bestMark} width="7" height="7" viewBox="0 0 7 7" aria-hidden focusable="false">
                                    <path d="M3.5 0L7 3.5 3.5 7 0 3.5z" />
                                  </svg>
                                  <span className="sr">Best in row: </span>
                                </>
                              )}
                              {fmtMetric(def, m.value)}
                            </span>
                            <span className={styles.ci}>
                              {m.lo != null && m.hi != null ? `${fmtMetric(def, m.lo)} to ${fmtMetric(def, m.hi)}` : def.group === "latency_ms" ? "ms" : "no interval"}
                            </span>
                            <Interval className={styles.scale} value={m.value} lo={m.lo} hi={m.hi} max={def.unit === "ms" ? latencyMax : 1} bar={def.unit === "ms"} />
                          </td>
                        );
                      })}
                    </tr>
                  );
                })}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
