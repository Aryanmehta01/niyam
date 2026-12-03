"use client";

import Link from "next/link";
import { useState, type ReactNode } from "react";
import { Glyph } from "@/components/system/Glyph";
import { Specimen, SpecimenTag } from "@/components/system/Specimen";
import type { Bucket, HistogramBin } from "@/lib/api/normalise";
import { cx, int, sourceType } from "@/lib/format";
import styles from "./Figures.module.css";

/* ------------------------------------------------------------------ panel */

interface PanelProps {
  title: string;
  status: "loading" | "ready" | "error";
  /** True when the ingest did not report this breakdown. */
  missing: boolean;
  /** The key in corpus_stats.json, named in the "not reported" note. */
  field: string;
  className?: string;
  children: ReactNode;
}

/** One figure of the composition section. An absent breakdown is stated, never drawn as zeros. */
export function Panel({ title, status, missing, field, className, children }: PanelProps) {
  return (
    <section className={cx(styles.panel, className)}>
      <h3 className={styles.panelTitle}>
        <span>{title}</span>
        {status === "ready" && !missing && <SpecimenTag />}
      </h3>
      {status === "ready" && !missing ? (
        <Specimen>{children}</Specimen>
      ) : (
        <div className={styles.void} data-status={status}>
          <p className={styles.voidTitle}>{status === "loading" ? "Reading" : status === "error" ? "Unavailable" : "Not reported"}</p>
          <p className={styles.voidNote}>
            {status === "loading"
              ? "Fetching corpus statistics."
              : status === "error"
                ? "Corpus statistics could not be loaded."
                : `The ingest run did not write ${field} to corpus_stats.json.`}
          </p>
        </div>
      )}
    </section>
  );
}

function share(count: number, total: number): string {
  if (total <= 0) return "";
  const p = (count / total) * 100;
  return `${p >= 10 || p === 0 ? p.toFixed(0) : p.toFixed(1)}%`;
}

function plural(n: number, one: string): string {
  return `${int(n)} ${one}${n === 1 ? "" : "s"}`;
}

/* ----------------------------------------------------------- source types */

/** Source types, largest first. Each row filters the document list below. */
export function TypeFigure({ buckets }: { buckets: Bucket[] }) {
  const total = buckets.reduce((s, b) => s + b.count, 0);
  const max = Math.max(...buckets.map((b) => b.count), 1);
  return (
    <ol className={styles.types}>
      {buckets.map((b) => (
        <li key={b.key}>
          <Link
            href={`/corpus?type=${encodeURIComponent(b.key)}#documents`}
            className={styles.type}
            aria-label={`${sourceType(b.key)}: ${plural(b.count, "document")}, ${share(b.count, total)} of the record. Show them in the list.`}
          >
            <span className={styles.typeCount}>{int(b.count)}</span>
            <span className={styles.typeName}>{sourceType(b.key)}</span>
            <span className={styles.typeShare}>{share(b.count, total)}</span>
            <Glyph name="arrow" size={11} className={styles.typeGo} />
            <span className={styles.track}>
              <span className={styles.fill} style={{ width: `${(b.count / max) * 100}%` }} />
            </span>
          </Link>
        </li>
      ))}
    </ol>
  );
}

/* -------------------------------------------------------- ruled bar figure */

interface Column {
  key: string;
  /** Text under the column. */
  axis: string;
  /** Whether the axis text is printed (dense axes print every nth). */
  axisShown: boolean;
  /** Name in the readout line. */
  label: string;
  count: number;
}

interface Mark {
  /** Position along the x axis, 0 to 1. */
  at: number;
  label: string;
}

/** Whole-number gridlines: a step of 1, 2 or 5 times a power of ten, at most four of them above zero. */
function scale(max: number): { top: number; ticks: number[] } {
  const raw = Math.max(max, 1) / 3;
  const p = 10 ** Math.floor(Math.log10(raw));
  const m = raw / p;
  const step = Math.max(1, (m <= 1 ? 1 : m <= 2 ? 2 : m <= 5 ? 5 : 10) * p);
  const top = Math.max(step, Math.ceil(max / step) * step);
  const ticks: number[] = [];
  for (let t = top; t >= 0; t -= step) ticks.push(t);
  return { top, ticks };
}

/**
 * Bars on a ruled ledger ground, hatched like an engraving. Every bar is a button: hover, focus
 * or tap moves the readout line to it. The peak is read out when nothing is selected.
 */
function Columns({ columns, noun, total, marks = [], describe }: { columns: Column[]; noun: string; total: number; marks?: Mark[]; describe: string }) {
  const [active, setActive] = useState<number | null>(null);
  const max = Math.max(...columns.map((c) => c.count), 0);
  const { top, ticks } = scale(max);
  const peak = columns.reduce((best, c, i) => (c.count > (columns[best]?.count ?? -1) ? i : best), 0);
  const shownIndex = active != null && active < columns.length ? active : peak;
  const shown = columns[shownIndex];
  if (!shown) return null;

  return (
    <div className={styles.columns}>
      <p className={styles.readout}>
        <span className={styles.readKey}>{shown.label}</span>
        <span className={styles.readVal}>
          {plural(shown.count, noun)}
          {total > 0 && <> · {share(shown.count, total)}</>}
          {active == null && columns.length > 1 && <> · largest</>}
        </span>
      </p>
      <div className={styles.scroller} role="group" aria-label={describe} tabIndex={-1}>
        <div className={styles.inner} style={{ ["--n" as string]: columns.length }}>
          <div className={styles.plot}>
            {ticks.map((t) => (
              <div key={t} className={styles.tick} style={{ bottom: `${(t / top) * 100}%` }} aria-hidden>
                <span>{int(t)}</span>
              </div>
            ))}
            {marks.length > 0 && (
              <div className={styles.marks} aria-hidden>
                {marks.map((m) => (
                  <div key={m.label} className={styles.mark} style={{ left: `${m.at * 100}%` }} data-flip={m.at > 0.7 || undefined}>
                    <span>{m.label}</span>
                  </div>
                ))}
              </div>
            )}
            <ol className={styles.bars}>
              {columns.map((c, i) => (
                <li key={c.key}>
                  <button
                    type="button"
                    className={styles.col}
                    data-on={i === shownIndex || undefined}
                    aria-label={`${c.label}: ${plural(c.count, noun)}`}
                    onClick={() => setActive(i)}
                    onFocus={() => setActive(i)}
                    onBlur={() => setActive(null)}
                    onPointerEnter={(e) => e.pointerType === "mouse" && setActive(i)}
                    onPointerLeave={(e) => e.pointerType === "mouse" && setActive(null)}
                  >
                    {c.count > 0 && <span className={styles.bar} style={{ height: `${(c.count / top) * 100}%` }} />}
                  </button>
                </li>
              ))}
            </ol>
          </div>
          <ol className={styles.axis} aria-hidden>
            {columns.map((c, i) => (
              <li key={c.key} data-on={i === shownIndex || undefined}>
                {c.axisShown && <span>{c.axis}</span>}
              </li>
            ))}
          </ol>
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ years */

export function YearFigure({ buckets }: { buckets: Bucket[] }) {
  const dated = buckets.filter((b) => /^\d{4}$/.test(b.key)).map((b) => ({ year: Number(b.key), count: b.count }));
  const other = buckets.filter((b) => !/^\d{4}$/.test(b.key));
  const total = buckets.reduce((s, b) => s + b.count, 0);

  let columns: Column[] = [];
  if (dated.length) {
    const from = Math.min(...dated.map((d) => d.year));
    const to = Math.max(...dated.map((d) => d.year));
    const byYear = new Map(dated.map((d) => [d.year, d.count]));
    const n = to - from + 1;
    // A year the ingest lists no documents for is an empty slot on the axis, so gaps stay visible.
    columns = Array.from({ length: n }, (_, i) => {
      const year = from + i;
      return {
        key: String(year),
        axis: n > 16 ? `’${String(year).slice(2)}` : String(year),
        axisShown: n <= 8 || (n <= 16 ? year % 2 === 0 : year % 5 === 0),
        label: String(year),
        count: byYear.get(year) ?? 0,
      };
    });
  }

  return (
    <div>
      {columns.length > 0 && (
        <Columns columns={columns} noun="document" total={total} describe="Documents by year of issue. Each bar is one year." />
      )}
      {other.length > 0 && (
        <p className={styles.footnote}>
          Outside the axis: {other.map((b) => `${b.key.replace(/_/g, " ")} ${int(b.count)}`).join(" · ")}
        </p>
      )}
      <p className={styles.footnote}>Year the document was issued, as recorded on its RBI page.</p>
    </div>
  );
}

/* ------------------------------------------------------------ departments */

const DEPT_FOLD = 10;

export function DepartmentFigure({ buckets }: { buckets: Bucket[] }) {
  const [all, setAll] = useState(false);
  const total = buckets.reduce((s, b) => s + b.count, 0);
  const max = Math.max(...buckets.map((b) => b.count), 1);
  const rows = all ? buckets : buckets.slice(0, DEPT_FOLD);
  return (
    <div>
      <ol className={styles.depts}>
        {rows.map((b, i) => (
          <li key={b.key} className={styles.dept}>
            <span className={styles.deptRank}>{String(i + 1).padStart(2, "0")}</span>
            <span className={styles.deptName}>{b.key === "unknown" ? "Not stated on the document" : b.key}</span>
            <span className={styles.deptCount}>
              {int(b.count)}
              <span className="sr"> documents, </span>
              <i>{share(b.count, total)}</i>
            </span>
            <span className={styles.track}>
              <span className={styles.fill} style={{ width: `${(b.count / max) * 100}%` }} />
            </span>
          </li>
        ))}
      </ol>
      {buckets.length > DEPT_FOLD && (
        <button type="button" className={styles.more} aria-expanded={all} onClick={() => setAll((v) => !v)}>
          {all ? `Show the first ${DEPT_FOLD}` : `Show all ${int(buckets.length)} departments`}
          <Glyph name="caret" size={11} style={{ transform: all ? "rotate(180deg)" : undefined }} />
        </button>
      )}
    </div>
  );
}

/* ----------------------------------------------------------------- tokens */

/** The chunker's own bounds (SPEC §5), drawn on the histogram when they fall inside its range. */
const BOUNDS: { value: number; label: string }[] = [
  { value: 80, label: "min 80" },
  { value: 350, label: "target 350" },
  { value: 520, label: "max 520" },
];

export function TokenFigure({ bins }: { bins: HistogramBin[] }) {
  const sorted = [...bins].sort((a, b) => a.from - b.from);
  const n = sorted.length;
  const total = sorted.reduce((s, b) => s + b.count, 0);
  const every = n <= 6 ? 1 : n <= 12 ? 2 : n <= 30 ? 5 : 10;
  const columns: Column[] = sorted.map((b, i) => ({
    key: `${b.from}-${b.to}`,
    axis: n <= 6 ? `${b.from}–${b.to}` : String(b.from),
    axisShown: i % every === 0,
    label: `${int(b.from)}–${int(b.to)} tokens`,
    count: b.count,
  }));
  const marks: Mark[] = [];
  for (const bound of BOUNDS) {
    const i = sorted.findIndex((b) => bound.value >= b.from && bound.value < b.to);
    const bin = sorted[i];
    if (!bin) continue;
    marks.push({ at: (i + (bound.value - bin.from) / (bin.to - bin.from)) / n, label: bound.label });
  }
  const outside = BOUNDS.length - marks.length;

  return (
    <div>
      <Columns columns={columns} noun="chunk" total={total} marks={marks} describe="Histogram of chunk length in tokens. Each bar is one bin." />
      <p className={styles.footnote}>
        The chunker aims for about 350 tokens, merges anything under about 80 into a sibling and never exceeds about 520.
        {outside > 0 && marks.length > 0 ? " Bounds outside the range of this histogram are not drawn." : ""}
        {marks.length === 0 ? " None of those bounds falls inside the range of this histogram." : ""}
      </p>
    </div>
  );
}
