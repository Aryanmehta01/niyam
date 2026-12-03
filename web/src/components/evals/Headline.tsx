"use client";

import { useRef, useState, type KeyboardEvent } from "react";
import { Glyph } from "@/components/system/Glyph";
import { Plate } from "@/components/system/Plate";
import { RollingNumber } from "@/components/system/RollingNumber";
import { Specimen } from "@/components/system/Specimen";
import { CONFIG_BLURB, CONFIG_LABEL, HEADLINE_PATH, comparison, readMetric, type Metric, type MetricDef } from "@/lib/api/normalise";
import type { EvalComparison, EvalRun, RetrievalConfig } from "@/lib/api/types";
import { cx, int } from "@/lib/format";
import styles from "./Headline.module.css";
import { Interval } from "./Interval";
import { diffUnit, fmtMetric, fmtP, fmtSigned, unitOf } from "./shared";
import { SlopeChart } from "./SlopeChart";

interface Props {
  run: EvalRun;
  configs: RetrievalConfig[];
  metrics: MetricDef[];
  def: MetricDef;
  onMetric: (key: string) => void;
}

type Tone = "better" | "worse" | "flat" | "missing";

interface Verdict {
  tone: Tone;
  head: string;
  body: string;
}

/** What the paired bootstrap supports, and nothing more. "Significant" appears only when the run says so. */
function verdict(def: MetricDef, cmp: EvalComparison | null): Verdict {
  if (!cmp || cmp.diff == null) {
    return { tone: "missing", head: "Not compared", body: "This run stores no paired comparison for this metric, so the difference is unsupported." };
  }
  const ci = cmp.ci_low != null && cmp.ci_high != null ? `95% CI ${fmtSigned(def, cmp.ci_low)} to ${fmtSigned(def, cmp.ci_high)}` : "interval not stored";
  if (cmp.significant) {
    const better = def.better === "higher" ? cmp.diff > 0 : cmp.diff < 0;
    return {
      tone: better ? "better" : "worse",
      head: better ? "Significant" : "Significantly worse",
      body: `${ci}, which excludes zero. ${fmtP(cmp.p_value)}.`,
    };
  }
  return { tone: "flat", head: "Not significant", body: `${ci}, which includes zero. ${fmtP(cmp.p_value)}.` };
}

function sampleN(run: EvalRun, c: RetrievalConfig, def: MetricDef): number | null {
  const w = run.configs[c]?.retrieval?.[def.key];
  if (w && typeof w === "object" && typeof w.n === "number") return w.n;
  return run.golden?.n_answerable ?? null;
}

function MetricSwitch({ metrics, value, onChange }: { metrics: MetricDef[]; value: string; onChange: (k: string) => void }) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const onKey = (e: KeyboardEvent, i: number) => {
    const step = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const n = (i + step + metrics.length) % metrics.length;
    refs.current[n]?.focus();
    const next = metrics[n];
    if (next) onChange(next.key);
  };
  return (
    <div className={styles.switch} role="radiogroup" aria-label="Metric">
      {metrics.map((m, i) => (
        <button
          key={m.key}
          ref={(el) => {
            refs.current[i] = el;
          }}
          type="button"
          role="radio"
          aria-checked={m.key === value}
          tabIndex={m.key === value ? 0 : -1}
          className={styles.option}
          onClick={() => onChange(m.key)}
          onKeyDown={(e) => onKey(e, i)}
        >
          {m.label}
        </button>
      ))}
    </div>
  );
}

/** The before/after: the headline path as three numerals, each step with the evidence for it, then the slope chart. */
export function Headline({ run, configs, metrics, def, onMetric }: Props) {
  const path = HEADLINE_PATH.filter((c) => configs.includes(c));
  const last = path[path.length - 1];
  const first = path[0];
  const [picked, setPicked] = useState<RetrievalConfig | null>(null);
  const active = picked && configs.includes(picked) ? picked : (last ?? configs[0]);

  const steps = path.map((c, i) => {
    const prev = i > 0 ? path[i - 1] : undefined;
    return {
      c,
      prev,
      m: readMetric(run.configs[c], def),
      cmp: prev ? comparison(run, def.key, prev, c) : null,
    };
  });
  const overall = first && last && first !== last ? comparison(run, def.key, first, last) : null;
  const overallVerdict = verdict(def, overall);
  const unit = unitOf(def);
  const long = steps.some((s) => s.m != null && fmtMetric(def, s.m.value).length > 4);

  if (!active) return null;

  return (
    <>
      <div className={styles.bar}>
        <MetricSwitch metrics={metrics} value={def.key} onChange={onMetric} />
        <p className={styles.metricNote}>
          <strong>{def.label}.</strong> {def.note} {def.better === "higher" ? "Higher is better." : "Lower is better."}
        </p>
      </div>

      <ol className={styles.steps} data-n={steps.length}>
        {steps.map(({ c, prev, m, cmp }, i) => {
          const v = verdict(def, cmp);
          const prevM = prev ? readMetric(run.configs[prev], def) : null;
          const diff = cmp?.diff ?? (m && prevM ? m.value - prevM.value : null);
          const n = sampleN(run, c, def);
          return (
            <li key={c} className={styles.step} data-final={c === last && steps.length > 1 ? "" : undefined}>
              <div className={styles.stepHead}>
                <span className={styles.stepCode}>
                  {String(i + 1).padStart(2, "0")} <span>{c}</span>
                </span>
                <span className={styles.stepName}>{CONFIG_LABEL[c]}</span>
              </div>

              <Specimen size="md" className={styles.figureHost}>
                {m ? (
                  <p className={cx(styles.figure, long && styles.figureLong)}>
                    <RollingNumber value={fmtMetric(def, m.value)} className={styles.numeral} delay={i * 140} />
                    {unit && <span className={styles.unit}>{unit}</span>}
                  </p>
                ) : (
                  <p className={cx(styles.figure, styles.figureNone)}>
                    <span aria-hidden>{"—"}</span>
                    <span className="sr">No value in this run.</span>
                  </p>
                )}
              </Specimen>

              {m && (
                <div className={styles.ci}>
                  <Interval value={m.value} lo={m.lo} hi={m.hi} />
                  <p className={styles.ciText}>
                    {m.lo != null && m.hi != null ? (
                      <>
                        95% CI {fmtMetric(def, m.lo)} to {fmtMetric(def, m.hi)}
                      </>
                    ) : (
                      "No interval stored"
                    )}
                    {n != null && <span> · n = {int(n)}</span>}
                  </p>
                </div>
              )}

              {prev ? (
                <div className={styles.delta} data-tone={v.tone}>
                  <p className={styles.deltaValue}>
                    {diff != null && diff !== 0 && <Glyph name={diff > 0 ? "up" : "down"} size={11} />}
                    <span className={styles.deltaNum}>
                      {fmtSigned(def, diff)}
                      {diff != null && diffUnit(def) && <small> {diffUnit(def)}</small>}
                    </span>
                    <span className={styles.deltaVs}>vs {CONFIG_LABEL[prev]}</span>
                  </p>
                  <p className={styles.verdict}>
                    <strong>{v.head}.</strong> {v.body}
                  </p>
                </div>
              ) : (
                <div className={styles.delta} data-tone="base">
                  <p className={styles.deltaValue}>
                    <span className={styles.deltaNum}>Baseline</span>
                  </p>
                  <p className={styles.verdict}>{CONFIG_BLURB[c]} Each later step is compared with the one before it.</p>
                </div>
              )}
            </li>
          );
        })}
      </ol>

      <div className={styles.lower}>
        <SlopeChart run={run} configs={configs} metrics={metrics} def={def} onMetric={onMetric} active={active} onActive={setPicked} />

        <div className={styles.side}>
          {first && last && first !== last && (
            <Plate tone="night" legend="End to end" serial={overall?.n != null ? `n = ${int(overall.n)}` : undefined} className={styles.plate}>
              <p className={styles.plateRoute}>
                {CONFIG_LABEL[first]} <Glyph name="arrow" size={11} /> {CONFIG_LABEL[last]}
                <span> · {def.label}</span>
              </p>
              <p className={styles.plateDiff} data-tone={overallVerdict.tone}>
                {overall?.diff != null ? (
                  <>
                    {fmtSigned(def, overall.diff)}
                    {diffUnit(def) && <small> {diffUnit(def)}</small>}
                  </>
                ) : (
                  "—"
                )}
              </p>
              <p className={styles.plateVerdict} data-tone={overallVerdict.tone}>
                <strong>{overallVerdict.head}.</strong> {overallVerdict.body}
              </p>
              <p className={styles.plateRead}>
                {overallVerdict.tone === "better" && "Paired over the same questions, the full pipeline finds more than the baseline, and resampling the questions does not undo that."}
                {overallVerdict.tone === "worse" && "Paired over the same questions, the full pipeline does worse than the baseline on this metric. That is a result too."}
                {overallVerdict.tone === "flat" &&
                  "The point estimate moved, but on this many questions the run cannot tell the two configurations apart on this metric. It is not shown as a win."}
                {overallVerdict.tone === "missing" && "Without the paired comparison, two overlapping intervals are not evidence either way."}
              </p>
            </Plate>
          )}

          <div className={styles.readout} aria-live="polite">
            <p className={styles.readoutHead}>
              <span>Reading</span> {CONFIG_LABEL[active]}
            </p>
            <ul className={styles.readoutList}>
              {metrics.map((m) => {
                const val: Metric | null = readMetric(run.configs[active], m);
                return (
                  <li key={m.key}>
                    <button type="button" className={styles.readoutRow} aria-pressed={m.key === def.key} onClick={() => onMetric(m.key)}>
                      <span className={styles.readoutName}>{m.label}</span>
                      <span className={styles.readoutValue}>
                        {fmtMetric(m, val?.value)}
                        {val && unitOf(m) && <small>{unitOf(m)}</small>}
                      </span>
                      <span className={styles.readoutCi}>
                        {val && val.lo != null && val.hi != null ? `${fmtMetric(m, val.lo)} to ${fmtMetric(m, val.hi)}` : "no interval"}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
            <p className={styles.readoutNote}>Choose a configuration on the chart to read its values; choose a row to draw that metric.</p>
          </div>
        </div>
      </div>
    </>
  );
}
