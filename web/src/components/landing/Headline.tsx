"use client";

import Link from "next/link";
import { Glyph } from "@/components/system/Glyph";
import { Folio } from "@/components/system/Label";
import { RollingNumber } from "@/components/system/RollingNumber";
import { Specimen } from "@/components/system/Specimen";
import { ApiError } from "@/lib/api/client";
import { useResource } from "@/lib/api/context";
import { comparison, CONFIG_LABEL, HEADLINE_PATH, isSampleRun, metricDef, readMetric } from "@/lib/api/normalise";
import type { EvalRun, RetrievalConfig } from "@/lib/api/types";
import { cx, date, pct } from "@/lib/format";
import styles from "./Headline.module.css";

const METRIC = "recall_at_5";

function Verdict({ run, a, b }: { run: EvalRun; a: RetrievalConfig; b: RetrievalConfig }) {
  const c = comparison(run, METRIC, a, b);
  if (!c || c.diff == null) return null;
  const pts = `${c.diff >= 0 ? "+" : "−"}${pct(Math.abs(c.diff))} pts`;
  const ci = c.ci_low != null && c.ci_high != null ? `95% CI ${pct(c.ci_low)} to ${pct(c.ci_high)}` : null;
  return (
    <p className={styles.verdict} data-ok={(c.significant && c.diff > 0) || undefined}>
      <span className={styles.delta}>{pts}</span>
      <span>
        {ci ? `${ci}. ` : ""}
        {c.significant ? "Paired bootstrap: the interval excludes zero." : "Paired bootstrap: the interval includes zero, so this is not a demonstrated gain."}
      </span>
    </p>
  );
}

/** The before/after numbers on the landing page. Always read from /api/evals/latest; never typed in. */
export function Headline() {
  const res = useResource(async (api, signal) => {
    try {
      return await api.evalLatest(signal);
    } catch (err) {
      // 404 means no run has been marked as the headline yet. That is a state, not a failure.
      if (err instanceof ApiError && err.status === 404) return null;
      throw err;
    }
  });
  const def = metricDef(METRIC);
  const run = res.status === "ready" ? res.data : null;
  const path = run ? HEADLINE_PATH.filter((c) => readMetric(run.configs[c], def!) != null) : HEADLINE_PATH;
  const sample = run ? isSampleRun(run) : false;

  return (
    <section className={styles.section} aria-labelledby="headline-title">
      <div className="wrap">
        <Folio n="01">
          <span id="headline-title">Measured, not claimed</span>
        </Folio>
        <div className={styles.grid}>
          <div className={styles.lede}>
            <h2 className={styles.title}>What each retrieval step is worth</h2>
            <p className={styles.body}>
              {def?.label}: the share of gold passages found in the top five results, on a hand-written question set, for
              the dense baseline, then with BM25 fused in, then with a cross-encoder reranking the fused list.
            </p>
            <Link href="/evals" className={styles.more}>
              Full evaluation, per question <Glyph name="arrow" />
            </Link>
          </div>

          <div className={styles.numbers}>
            {res.status === "loading" && <p className={styles.state}>Reading the latest evaluation run</p>}
            {res.status === "error" && <p className={styles.state}>The evaluation run could not be loaded: {res.error}</p>}
            {res.status === "ready" && !run && (
              <p className={styles.state}>
                No evaluation run has been published yet. Until one is, there are no numbers to show here, and none are shown.
              </p>
            )}
            {run && path.length === 0 && <p className={styles.state}>The latest run does not report {def?.label}.</p>}
            {run && path.length > 0 && (
              <Specimen size="lg">
                <ol className={styles.steps} style={{ ["--n" as string]: path.length }}>
                  {path.map((c, i) => {
                    const m = readMetric(run.configs[c], def!);
                    const prev = path[i - 1];
                    return (
                      <li key={c} className={cx(styles.step, i === path.length - 1 && styles.last)}>
                        <p className={styles.config}>
                          <span>{String(i + 1).padStart(2, "0")}</span> {CONFIG_LABEL[c]}
                        </p>
                        <p className={styles.value}>
                          <RollingNumber value={pct(m?.value)} delay={i * 220} />
                          <span className={styles.unit}>%</span>
                        </p>
                        <p className={styles.ci}>
                          {m?.lo != null && m?.hi != null ? `95% CI ${pct(m.lo)} to ${pct(m.hi)}` : "interval not reported"}
                        </p>
                        {prev && <Verdict run={run} a={prev} b={c} />}
                      </li>
                    );
                  })}
                </ol>
              </Specimen>
            )}
            {run && (
              <p className={styles.source}>
                {sample && <strong>Sample data, not a result. </strong>}
                Run {run.id} · {date(run.created_at)} · {run.golden?.n ?? "?"} questions
                {run.corpus ? ` · ${run.corpus.documents} documents` : ""}
                {run.status === "partial" ? " · partial run" : ""}
              </p>
            )}
          </div>
        </div>
      </div>
    </section>
  );
}
