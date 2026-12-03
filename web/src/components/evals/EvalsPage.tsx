"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Guilloche } from "@/components/guilloche/Guilloche";
import { Glyph } from "@/components/system/Glyph";
import { ApiError } from "@/lib/api/client";
import { useApi, useResource } from "@/lib/api/context";
import type { EvalRun, EvalRunSummary } from "@/lib/api/types";
import { cx, date, int } from "@/lib/format";
import styles from "./Evals.module.css";
import { RunView } from "./RunView";

const HEADLINE_COMMAND = "uv run python -m niyam.evals run --configs dense,bm25,hybrid,hybrid_rerank --answers --headline";

function missing(err: unknown): null {
  if (err instanceof ApiError && err.status === 404) return null;
  throw err;
}

function optionLabel(r: EvalRunSummary): string {
  const tags = [r.headline && "headline", r.fake && "sample"].filter(Boolean).join(", ");
  return `${r.label || r.id} · ${date(r.created_at)} · ${int(r.n_questions)} questions${tags ? ` · ${tags}` : ""}`;
}

/** `/evals`: picks the run from the URL, loads it, and hands it to the instrument panel. */
export function EvalsPage() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const { connection } = useApi();
  const runId = params.get("run");
  const openQuestion = params.get("q");

  // A 404 is an answer, not a failure: it resolves to null and gets its own plain message.
  const run = useResource<EvalRun | null>(
    (api, signal) => (runId ? api.evalRun(runId, signal) : api.evalLatest(signal)).catch(missing),
    runId ?? "@latest",
  );
  const runs = useResource<EvalRunSummary[]>((api, signal) => api.evalRuns(signal), "runs");
  const list = runs.data ?? [];

  const setParams = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(params.toString());
    for (const [k, v] of Object.entries(patch)) {
      if (v == null || v === "") next.delete(k);
      else next.set(k, v);
    }
    const qs = next.toString();
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  };

  const known = runId == null || list.some((r) => r.id === runId);

  return (
    <div className={cx(styles.page, "onNight")}>
      <div className="wrap">
        <header className={styles.top}>
          <div className={styles.titleCol}>
            <p className={styles.kicker}>
              <span className={styles.kickerN}>Evaluation</span>
              <span>one run file, rendered as it is</span>
            </p>
            <h1 className={cx(styles.title, "press")}>What it retrieves, how often, and where it fails.</h1>
          </div>
          <div className={styles.pick}>
            <label className={styles.pickLabel} htmlFor="evals-run">
              Run
            </label>
            <div className={styles.selectWrap}>
              <select
                id="evals-run"
                className={styles.select}
                value={runId ?? ""}
                onChange={(e) => setParams({ run: e.target.value || null, q: null })}
              >
                <option value="">Latest headline run</option>
                {!known && runId && <option value={runId}>{runId}</option>}
                {list.map((r) => (
                  <option key={r.id} value={r.id}>
                    {optionLabel(r)}
                  </option>
                ))}
              </select>
              <Glyph name="caret" className={styles.selectCaret} />
            </div>
            <p className={styles.pickNote}>
              {runs.status === "loading" && "Reading the list of stored runs."}
              {runs.status === "error" && "The list of stored runs could not be read."}
              {runs.status === "ready" &&
                `${int(list.length)} stored ${list.length === 1 ? "run" : "runs"}${connection === "sample" ? " in the sample files" : ""}. The address of this page selects the run.`}
            </p>
          </div>
        </header>

        {run.status === "loading" && (
          <div className={styles.state} role="status">
            <div className={styles.stateFigure}>
              <Guilloche seed={7} state="retrieving" tone="night" />
            </div>
            <p className={styles.stateLine}>Reading the run file</p>
          </div>
        )}

        {run.status === "error" && (
          <div className={styles.notice} role="alert">
            <p className={styles.noticeTag}>Not loaded</p>
            <h2 className={styles.noticeTitle}>The run could not be read.</h2>
            <p className={styles.noticeBody}>
              The request failed with: <code className={styles.code}>{run.error}</code>. Nothing is shown rather than something stale.
            </p>
          </div>
        )}

        {run.status === "ready" && run.data == null && (
          <div className={styles.notice}>
            <p className={styles.noticeTag}>404</p>
            {runId ? (
              <>
                <h2 className={styles.noticeTitle}>
                  There is no stored run with the id <code className={styles.code}>{runId}</code>.
                </h2>
                <p className={styles.noticeBody}>Pick one from the list above, or clear the selection to see the headline run.</p>
              </>
            ) : (
              <>
                <h2 className={styles.noticeTitle}>No run has been marked as headline yet.</h2>
                <p className={styles.noticeBody}>
                  This page shows the run the harness has marked as the headline. Sample runs and partial runs are refused, so until a
                  complete run on the real corpus is marked there is nothing to show here. To produce and mark one:
                </p>
                <pre className={styles.command} tabIndex={0} aria-label="Command to produce the headline run">
                  <code>{HEADLINE_COMMAND}</code>
                </pre>
                {list.length > 0 && <p className={styles.noticeBody}>Stored runs that are not the headline can still be opened from the list above.</p>}
              </>
            )}
          </div>
        )}

        {run.status === "ready" && run.data && (
          <RunView key={run.data.id} run={run.data} openQuestion={openQuestion} onQuestion={(id) => setParams({ q: id })} />
        )}
      </div>
    </div>
  );
}
