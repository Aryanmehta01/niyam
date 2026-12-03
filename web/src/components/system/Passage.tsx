import type { ReactNode } from "react";
import { cx } from "@/lib/format";
import styles from "./Passage.module.css";

/**
 * Renders the text of one chunk as the ingest wrote it: paragraphs, pipe tables, footnote markers
 * (`[^1]`) and the `[image not reproduced]` placeholder. Offsets are kept against the original
 * string so a verified quote (`mark`) can be underlined wherever it falls, including inside a table.
 */

interface Span {
  start: number;
  end: number;
}

type Block =
  | { kind: "para"; start: number; end: number }
  | { kind: "image"; start: number }
  | { kind: "table"; start: number; rows: Span[][] };

const IMAGE = /^\[image not reproduced\]$/i;
const RULE_ROW = /^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?$/;

function cells(line: string, at: number): Span[] {
  const out: Span[] = [];
  let from = line.startsWith("|") ? 1 : 0;
  const stop = line.endsWith("|") && line.length > 1 ? line.length - 1 : line.length;
  for (let i = from; i <= stop; i++) {
    if (i === stop || (line[i] === "|" && line[i - 1] !== "\\")) {
      let a = from;
      let b = i;
      while (a < b && /\s/.test(line[a] as string)) a++;
      while (b > a && /\s/.test(line[b - 1] as string)) b--;
      out.push({ start: at + a, end: at + b });
      from = i + 1;
    }
  }
  return out;
}

export function parsePassage(text: string): Block[] {
  const blocks: Block[] = [];
  let para: Span | null = null;
  let table: { start: number; rows: Span[][] } | null = null;
  const flush = () => {
    if (para) blocks.push({ kind: "para", ...para });
    if (table && table.rows.length) blocks.push({ kind: "table", ...table });
    para = null;
    table = null;
  };
  let at = 0;
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    const lineStart = at + raw.indexOf(line);
    if (!line) flush();
    else if (IMAGE.test(line)) {
      flush();
      blocks.push({ kind: "image", start: lineStart });
    } else if (line.startsWith("|") && line.length > 1) {
      if (para) flush();
      table ??= { start: lineStart, rows: [] };
      if (!RULE_ROW.test(line)) table.rows.push(cells(line, lineStart));
    } else {
      if (table) flush();
      if (para) para.end = lineStart + line.length;
      else para = { start: lineStart, end: lineStart + line.length };
    }
    at += raw.length + 1;
  }
  flush();
  return blocks;
}

const FOOTNOTE = /\[\^([^\]\s]{1,6})\]/g;

function plain(text: string, key: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  for (const m of text.matchAll(FOOTNOTE)) {
    if (m.index > last) out.push(text.slice(last, m.index));
    out.push(
      <sup key={`${key}:${m.index}`} className={styles.fn}>
        <span className="sr">footnote </span>
        {m[1]}
      </sup>,
    );
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

interface Props {
  text: string;
  /** Offsets of the verified quote in `text`. */
  mark?: Span | null;
  markClassName?: string;
  className?: string;
}

export function Passage({ text, mark, markClassName, className }: Props) {
  const inline = (a: number, b: number): ReactNode => {
    if (!mark || mark.end <= a || mark.start >= b) return plain(text.slice(a, b), `${a}`);
    const m0 = Math.max(a, mark.start);
    const m1 = Math.min(b, mark.end);
    return (
      <>
        {plain(text.slice(a, m0), `${a}`)}
        <mark className={markClassName}>{plain(text.slice(m0, m1), `${m0}`)}</mark>
        {plain(text.slice(m1, b), `${m1}`)}
      </>
    );
  };

  return (
    <div className={cx(styles.passage, className)}>
      {parsePassage(text).map((b) => {
        if (b.kind === "para")
          return (
            <p key={b.start} className={styles.para}>
              {inline(b.start, b.end)}
            </p>
          );
        if (b.kind === "image")
          return (
            <p key={b.start} className={styles.image}>
              <span aria-hidden="true" className={styles.imageBox} />
              Image in the original, not reproduced here. Usually a formula: read it on rbi.org.in.
            </p>
          );
        const [head, ...body] = b.rows;
        const cols = Math.max(...b.rows.map((r) => r.length));
        return (
          // Scrolls sideways on its own, so a wide table never widens the page.
          <div key={b.start} className={styles.tableWrap} tabIndex={0} role="group" aria-label={`Table, ${cols} columns, ${body.length} rows`}>
            <table className={styles.table}>
              {head && body.length > 0 && (
                <thead>
                  <tr>
                    {head.map((c) => (
                      <th key={c.start} scope="col">
                        {inline(c.start, c.end)}
                      </th>
                    ))}
                  </tr>
                </thead>
              )}
              <tbody>
                {(body.length ? body : b.rows).map((r, i) => (
                  <tr key={i}>
                    {r.map((c) => (
                      <td key={c.start}>{inline(c.start, c.end)}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        );
      })}
    </div>
  );
}
