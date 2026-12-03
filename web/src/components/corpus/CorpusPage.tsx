"use client";

import { Suspense } from "react";
import { Guilloche } from "@/components/guilloche/Guilloche";
import { Folio } from "@/components/system/Label";
import { Plate } from "@/components/system/Plate";
import { RollingNumber } from "@/components/system/RollingNumber";
import { Specimen, SpecimenTag } from "@/components/system/Specimen";
import { useApi, useResource } from "@/lib/api/context";
import { normaliseCorpusStats, type CoverageGaps, type CorpusStats } from "@/lib/api/normalise";
import { cx, date, dateTime, int } from "@/lib/format";
import { Browser } from "./Browser";
import styles from "./CorpusPage.module.css";
import { DepartmentFigure, Panel, TokenFigure, TypeFigure, YearFigure } from "./Figures";

type Status = "loading" | "ready" | "error";

function text(v: unknown): string | null {
  return typeof v === "string" && v.trim() ? v : null;
}

/** A headline count. A missing figure is said to be missing: it is never drawn as a zero. */
function Stat({ label, value, status, size, note }: { label: string; value: number | null; status: Status; size: "xl" | "lg"; note?: string | null }) {
  return (
    <div className={cx(styles.stat, styles[size])}>
      <p className={styles.statLabel}>
        {label} <SpecimenTag />
      </p>
      {status === "ready" && value != null ? (
        <Specimen size="md" className={styles.statHost}>
          <RollingNumber value={int(value)} className={styles.numeral} />
        </Specimen>
      ) : (
        <p className={styles.noFigure} data-status={status}>
          {status === "loading" ? "Reading" : status === "error" ? "Unavailable" : "Not reported"}
        </p>
      )}
      {note && <p className={styles.statNote}>{note}</p>}
    </div>
  );
}

function CutOff({ stats, status, indexBuilt }: { stats: CorpusStats | null; status: Status; indexBuilt: string | null }) {
  const cutoff = text(stats?.cutoff);
  const generated = text(stats?.generatedAt);
  return (
    <Plate as="aside" className={styles.cutoff} legend="Cut-off" aria-label="Cut-off date of the corpus">
      <div className={styles.cutoffBody}>
        <p className={styles.cutoffText}>
          {cutoff ? (
            <>
              The newest document in the record was issued on <strong>{date(cutoff)}</strong>
              {stats?.earliest ? <>, the oldest on {date(stats.earliest)}</> : null}. Anything the RBI issued, amended or withdrew
              after the crawl is not in it, and no answer here can reflect it.
            </>
          ) : (
            <>
              The record has a cut-off date: it was crawled once and has not followed the RBI since. Anything issued, amended or
              withdrawn after the crawl is not in it.{" "}
              {status === "ready"
                ? "The ingest did not report the date itself, so check the newest issue date in the list below before relying on anything recent."
                : null}
            </>
          )}
        </p>
        <dl className={styles.cutoffMeta}>
          <div>
            <dt>Newest document</dt>
            <dd>{cutoff ? date(cutoff) : status === "loading" ? "…" : "not reported"}</dd>
          </div>
          <div>
            <dt>Last crawled</dt>
            <dd>{stats?.crawledAt ? date(stats.crawledAt) : status === "loading" ? "…" : "not reported"}</dd>
          </div>
          <div>
            <dt>Statistics generated</dt>
            <dd>{generated ? dateTime(generated) : status === "loading" ? "…" : "not reported"}</dd>
          </div>
          <div>
            <dt>Index built</dt>
            <dd>{indexBuilt ? dateTime(indexBuilt) : "not reported"}</dd>
          </div>
        </dl>
      </div>
    </Plate>
  );
}

/** What the ingest knows it left out. Shown as plainly as what it took in. */
function Gaps({ gaps }: { gaps: CoverageGaps }) {
  const rows: { n: number; what: string; why: string }[] = [];
  if (gaps.annexPdfs)
    rows.push({
      n: gaps.annexPdfs,
      what: "annex PDFs not ingested",
      why: `Attached to ${gaps.documentsWithAnnexPdfs != null ? int(gaps.documentsWithAnnexPdfs) : "some"} documents. Only the page text of a document is indexed, so a form, format or schedule that lives in an annex PDF cannot be found or cited.`,
    });
  if (gaps.images)
    rows.push({
      n: gaps.images,
      what: "images not reproduced",
      why: `In ${gaps.documentsWithImages != null ? int(gaps.documentsWithImages) : "some"} documents, mostly formulas set as pictures. The passage carries a marker where the image was; the formula itself is missing.`,
    });
  for (const e of gaps.excluded) rows.push({ n: e.count, what: `left out at crawl: ${e.key}`, why: "Listed by the RBI but deliberately not indexed." });
  if (!rows.length) return null;
  return (
    <section className={styles.gaps} aria-labelledby="gaps-title">
      <h3 id="gaps-title" className={styles.gapsTitle}>
        What is known to be missing
      </h3>
      <ol className={styles.gapsList}>
        {rows.map((r) => (
          <li key={r.what}>
            <span className={cx("tnum", styles.gapsN)}>{int(r.n)}</span>
            <span className={styles.gapsWhat}>{r.what}</span>
            <span className={styles.gapsWhy}>{r.why}</span>
          </li>
        ))}
      </ol>
    </section>
  );
}

export function CorpusPage() {
  const { health } = useApi();
  const res = useResource((api, signal) => api.corpusStats(signal).then(normaliseCorpusStats));
  const stats = res.status === "ready" ? res.data : null;
  const status: Status = res.status;
  const perDoc = stats?.documents && stats.chunks != null ? stats.chunks / stats.documents : null;

  return (
    <div className={styles.page}>
      <header className={cx("wrap", styles.hero)}>
        <Folio n="01">The record</Folio>
        <div className={cx("grid", styles.heroGrid)}>
          <h1 className={cx("display", "press", styles.h1)}>
            What is
            <br />
            indexed
          </h1>
          <p className={cx("rise", styles.lede)}>
            Niyam answers only from the documents counted on this page: a subset of what the Reserve Bank of India has published,
            taken from rbi.org.in, parsed, cut into passages and indexed. If a direction is not in this list, the system has never
            read it.
          </p>

          <div className={styles.docs}>
            <Stat
              label="Documents"
              value={stats?.documents ?? null}
              status={status}
              size="xl"
              note={status === "ready" && stats?.documents != null ? "Master directions, master circulars, notifications and FAQs." : null}
            />
          </div>
          <div className={styles.chunks}>
            <Stat
              label="Chunks"
              value={stats?.chunks ?? null}
              status={status}
              size="lg"
              note={
                perDoc != null
                  ? `${perDoc.toFixed(1)} per document on average. A chunk is the unit that is retrieved, ranked and cited.`
                  : status === "ready"
                    ? "A chunk is the unit that is retrieved, ranked and cited."
                    : null
              }
            />
            {stats?.tokens != null && (
              <p className={styles.tokens}>
                <span className="tnum">{int(stats.tokens)}</span> tokens in all
              </p>
            )}
          </div>
        </div>

        {status === "error" && (
          <p className={styles.error} role="alert">
            Corpus statistics could not be loaded ({res.error}). The document list below is fetched separately.
          </p>
        )}

        <CutOff stats={stats} status={status} indexBuilt={health?.index_built_at ?? null} />
      </header>

      <section className={cx("wrap", styles.section)} aria-labelledby="composition">
        <Folio n="02">
          <span id="composition">Composition</span>
        </Folio>
        <div className={cx("grid", styles.sectionHead)}>
          <h2 className={styles.h2}>What the record is made of</h2>
          <p className={styles.sectionLede}>
            Counts come from <code>corpus_stats.json</code>, written by the ingest run that built the index. A panel the ingest did
            not fill says so.
          </p>
        </div>

        <div className={cx("grid", styles.figures)} aria-busy={status === "loading"}>
          <Panel className={styles.fType} title="Documents by source type" status={status} missing={!stats?.byType.length} field="by_type">
            {stats && <TypeFigure buckets={stats.byType} />}
          </Panel>
          <Panel className={styles.fYear} title="Documents by year of issue" status={status} missing={!stats?.byYear.length} field="by_year">
            {stats && <YearFigure buckets={stats.byYear} />}
          </Panel>
          <Panel className={styles.fDept} title="Documents by department" status={status} missing={!stats?.byDepartment.length} field="by_department">
            {stats && <DepartmentFigure buckets={stats.byDepartment} />}
          </Panel>
          <Panel className={styles.fTokens} title="Chunk length, in tokens" status={status} missing={!stats?.tokenHistogram.length} field="token_histogram">
            {stats && <TokenFigure bins={stats.tokenHistogram} />}
          </Panel>
        </div>

        {stats?.gaps && <Gaps gaps={stats.gaps} />}
      </section>

      <Guilloche seed={1934} shape="band" className={styles.band} />

      <section className={cx("wrap", styles.section)} id="documents" aria-labelledby="documents-title">
        <Folio n="03">
          <span id="documents-title">Documents</span>
        </Folio>
        <Suspense fallback={<div className={styles.browserFallback} />}>
          <Browser byType={stats?.byType ?? []} />
        </Suspense>
      </section>
    </div>
  );
}
