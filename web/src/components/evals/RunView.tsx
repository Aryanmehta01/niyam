"use client";

import { useState } from "react";
import { Guilloche } from "@/components/guilloche/Guilloche";
import { Folio } from "@/components/system/Label";
import { SpecimenTag } from "@/components/system/Specimen";
import { CONFIG_LABEL, HEADLINE_PATH, METRICS, isSampleRun, readMetric, runConfigs } from "@/lib/api/normalise";
import type { EvalRun, RetrievalConfig } from "@/lib/api/types";
import { cx, dateTime, int, pct } from "@/lib/format";
import { seedOf } from "@/lib/hash";
import { Abstention } from "./Abstention";
import styles from "./Evals.module.css";
import { Headline } from "./Headline";
import { Latency } from "./Latency";
import { Matrix } from "./Matrix";
import { MetricTable } from "./MetricTable";
import { typeLabel } from "./shared";

interface Props {
  run: EvalRun;
  openQuestion: string | null;
  onQuestion: (id: string | null) => void;
}

function num(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

/** One run, top to bottom. Nothing here is typed in by hand: every figure is read from the run file. */
export function RunView({ run, openQuestion, onQuestion }: Props) {
  const configs = runConfigs(run);
  const retrieval = METRICS.filter((m) => m.group === "retrieval" && configs.some((c) => readMetric(run.configs[c], m) != null));
  const [picked, setPicked] = useState("recall_at_5");
  const def = retrieval.find((m) => m.key === picked) ?? retrieval[0] ?? null;

  const sample = isSampleRun(run);
  const golden = run.golden;
  const nQuestions = golden?.n ?? run.per_question.length;
  const nAnswerable = golden?.n_answerable ?? null;
  const path = HEADLINE_PATH.filter((c) => configs.includes(c));
  const settings = run.settings ?? {};
  const boot = settings.bootstrap;
  const resamples = num(boot) ?? (boot && typeof boot === "object" ? num((boot as Record<string, unknown>).resamples) : null);
  const seed = boot && typeof boot === "object" ? num((boot as Record<string, unknown>).seed) : null;
  const threshold = num(settings.match_threshold);
  const topK = num(settings.top_k);
  const answerConfigs = Array.isArray(settings.answer_configs) ? (settings.answer_configs as unknown[]).filter((x): x is string => typeof x === "string") : [];
  const usage = run.judge_usage;
  const tag = <SpecimenTag className={styles.folioTag} />;

  return (
    <>
      {sample && (
        <p className={styles.band} role="note">
          <strong className={styles.bandTag}>Sample data, not a result</strong>
          <span className={styles.bandText}>
            {run.fake
              ? "This run is flagged as fake by the harness: its offline demo, on a fictional corpus with stand-in models. "
              : "This run is a placeholder fixture written for the interface. "}
            The arithmetic below is real, the inputs are not. No number on this page measures Niyam.
          </span>
        </p>
      )}

      {run.status === "partial" && (
        <p className={styles.band} role="note">
          <strong className={styles.bandTag}>Partial run</strong>
          <span className={styles.bandText}>
            This run did not finish. {run.status_reason ? `Recorded reason: ${run.status_reason}` : "The harness did not record why."} Treat every
            aggregate below as covering only what completed.
          </span>
        </p>
      )}

      {run.answers_skipped_reason && (
        <p className={cx(styles.band, styles.bandQuiet)} role="note">
          <strong className={styles.bandTag}>Answers skipped</strong>
          <span className={styles.bandText}>{run.answers_skipped_reason}</span>
        </p>
      )}

      {run.judge_skipped_reason && (
        <p className={cx(styles.band, styles.bandQuiet)} role="note">
          <strong className={styles.bandTag}>Judge skipped</strong>
          <span className={styles.bandText}>{run.judge_skipped_reason}</span>
        </p>
      )}

      <section className={styles.head} aria-label="Run details">
        <p className={styles.lede}>
          <strong>
            {int(configs.length)} retrieval {configs.length === 1 ? "configuration" : "configurations"}, the same {int(nQuestions)} questions.
          </strong>{" "}
          Intervals are bootstrap over questions. A difference is called significant only where the paired comparison stored in the run excludes
          zero. Misses are listed with everything else.
        </p>

        <dl className={styles.ledger}>
          <div className={styles.field}>
            <dt>Run</dt>
            <dd>
              {run.label || "unlabelled"} <span className={styles.serial}>{run.id}</span>
            </dd>
          </div>
          <div className={styles.field}>
            <dt>Created</dt>
            <dd>{dateTime(run.created_at)}</dd>
          </div>
          <div className={styles.field}>
            <dt>Commit</dt>
            <dd>
              {run.git_sha || "not recorded"}
              {run.schema_version != null && <small> · schema {String(run.schema_version)}</small>}
            </dd>
          </div>
          <div className={styles.field}>
            <dt>Corpus</dt>
            <dd>{run.corpus ? `${int(run.corpus.documents)} documents · ${int(run.corpus.chunks)} chunks` : "not recorded"}</dd>
          </div>
          <div className={styles.field}>
            <dt>Golden set</dt>
            <dd>
              {golden ? (
                <>
                  {int(golden.n)} questions
                  {nAnswerable != null && ` · ${int(nAnswerable)} answerable`}
                  <small> · v {golden.version}</small>
                </>
              ) : (
                `${int(run.per_question.length)} questions`
              )}
            </dd>
          </div>
          <div className={styles.field}>
            <dt>Status</dt>
            <dd>
              {run.status ?? "not recorded"}
              {run.mode && <small> · {run.mode.replace(/_/g, " ")}</small>}
            </dd>
          </div>
          {golden?.by_type && Object.keys(golden.by_type).length > 0 && (
            <div className={cx(styles.field, styles.fieldWide)}>
              <dt>Questions by type</dt>
              <dd className={styles.pairs}>
                {Object.entries(golden.by_type).map(([t, n]) => (
                  <span key={t}>
                    {typeLabel(t)} {int(n)}
                  </span>
                ))}
              </dd>
            </div>
          )}
          <div className={styles.field}>
            <dt>Settings</dt>
            <dd>
              {[topK != null && `top ${int(topK)}`, threshold != null && `match ${pct(threshold, 0)}%`, resamples != null && `${int(resamples)} resamples`]
                .filter(Boolean)
                .join(" · ") || "not recorded"}
            </dd>
          </div>
          {run.models && Object.keys(run.models).length > 0 && (
            <div className={cx(styles.field, styles.fieldWide)} style={{ gridColumn: "1 / -1" }}>
              <dt>Models</dt>
              <dd className={styles.pairs}>
                {Object.entries(run.models).map(([role, name]) => (
                  <span key={role}>
                    <small>{role}</small> {name}
                  </span>
                ))}
              </dd>
            </div>
          )}
        </dl>
      </section>

      <div className={styles.bandFigure}>
        <Guilloche seed={seedOf(run.id)} shape="band" tone="night" state="settled" />
      </div>

      {def && path.length > 0 && (
        <section className={styles.section} aria-labelledby="evals-headline">
          <Folio n="01" tone="night">
            Before and after {tag}
          </Folio>
          <div className={styles.sectionHead}>
            <h2 id="evals-headline" className={styles.h2}>
              {path.map((c) => CONFIG_LABEL[c]).join(" → ")}
            </h2>
            <p className={styles.sectionNote}>
              The path the product takes from its baseline to the pipeline it ships. Each step is compared with the one before it over the same
              questions.
            </p>
          </div>
          <Headline run={run} configs={configs} metrics={retrieval} def={def} onMetric={setPicked} />
        </section>
      )}

      <section className={styles.section} aria-labelledby="evals-table">
        <Folio n="02" tone="night">
          Every metric, every configuration {tag}
        </Folio>
        <div className={styles.sectionHead}>
          <h2 id="evals-table" className={styles.h2}>
            The full table
          </h2>
          <p className={styles.sectionNote}>
            Point estimate, then the 95% interval. The mark for best in a row goes by the point estimate alone, so read the interval before reading
            the mark.
          </p>
        </div>
        <MetricTable run={run} configs={configs} selected={def?.key ?? null} onMetric={setPicked} />
      </section>

      <section className={styles.section} aria-labelledby="evals-matrix" id="questions">
        <Folio n="03" tone="night">
          Question by question {tag}
        </Folio>
        <div className={styles.sectionHead}>
          <h2 id="evals-matrix" className={styles.h2}>
            Where the gold passage ranked
          </h2>
          <p className={styles.sectionNote}>
            One row per question, one cell per configuration: the best rank at which a gold passage was found
            {topK != null ? ` in the top ${int(topK)}` : ""}. Open a row to see exactly what was retrieved.
          </p>
        </div>
        <Matrix run={run} configs={configs} topK={topK ?? 10} open={openQuestion} onOpen={onQuestion} />
      </section>

      <div className={styles.pair}>
        <section className={styles.section} aria-labelledby="evals-abstention">
          <Folio n="04" tone="night">
            Abstention {tag}
          </Folio>
          <div className={styles.sectionHead} style={{ gridTemplateColumns: "minmax(0, 1fr)" }}>
            <h2 id="evals-abstention" className={styles.h2}>
              Refusing when the record is silent
            </h2>
            <p className={styles.sectionNote}>
              &ldquo;Unanswerable&rdquo; is the positive class. A false abstention is an answerable question the system refused.
            </p>
          </div>
          <Abstention run={run} configs={configs} />
        </section>

        <section className={styles.section} aria-labelledby="evals-latency">
          <Folio n="05" tone="night">
            Latency {tag}
          </Folio>
          <div className={styles.sectionHead} style={{ gridTemplateColumns: "minmax(0, 1fr)" }}>
            <h2 id="evals-latency" className={styles.h2}>
              What each step costs
            </h2>
            <p className={styles.sectionNote}>Retrieval pipeline only, one request at a time, on the machine that ran the harness. One shared scale.</p>
          </div>
          <Latency run={run} configs={configs} />
        </section>
      </div>

      <section className={styles.section} aria-labelledby="evals-method">
        <Folio n="06" tone="night">
          How to read this
        </Folio>
        <h2 id="evals-method" className="sr">
          Method and limits
        </h2>
        <div className={styles.method}>
          <div className={styles.methodItem}>
            <h3>Relevance</h3>
            <p>
              Gold passages are anchored by their text, not by chunk ids, so they survive re-chunking. A passage counts as found at rank k when the
              top k chunks from its document together cover {threshold != null ? <b>{pct(threshold, 0)}%</b> : "the set share"} of it.
            </p>
          </div>
          <div className={styles.methodItem}>
            <h3>Intervals</h3>
            <p>
              Percentile bootstrap over questions
              {resamples != null && (
                <>
                  , <b>{int(resamples)}</b> resamples
                </>
              )}
              {seed != null && (
                <>
                  , seed <b>{seed}</b>
                </>
              )}
              , 95%. Unanswerable questions are left out of the retrieval metrics
              {nAnswerable != null && (
                <>
                  , so those rest on <b>{int(nAnswerable)}</b> questions
                </>
              )}
              .
            </p>
          </div>
          <div className={styles.methodItem}>
            <h3>Comparisons</h3>
            <p>
              A paired bootstrap of the mean per-question difference between two configurations. This run stores{" "}
              <b>{int(run.comparisons?.length ?? 0)}</b> of them. With that many, a few would cross the line by chance; none is corrected for it.
            </p>
          </div>
          <div className={styles.methodItem}>
            <h3>Limits</h3>
            <p>
              The golden set is small and was written for this project. Wide intervals are the honest size of the evidence, not a rendering choice.
              {answerConfigs.length > 0 && <> Answers were generated only for {answerConfigs.map((c) => CONFIG_LABEL[c as RetrievalConfig] ?? c).join(" and ")}.</>}
            </p>
            {usage && (usage.calls != null || usage.input_tokens != null) && (
              <p>
                Judge: <b>{int(usage.calls ?? 0)}</b> calls, <b>{int(usage.cache_hits ?? 0)}</b> cache hits, <b>{int(usage.input_tokens ?? 0)}</b> tokens in,{" "}
                <b>{int(usage.output_tokens ?? 0)}</b> out.
              </p>
            )}
          </div>
        </div>
      </section>
    </>
  );
}
