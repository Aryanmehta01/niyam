import type { ReactNode } from "react";

/**
 * A deliberately small Markdown renderer for answers: paragraphs, lists, headings, bold, italic,
 * inline code and `[n]` citation markers. Nothing is ever injected as HTML, so model output
 * cannot carry markup into the page.
 */

export type MarkerRenderer = (marker: string, key: string) => ReactNode;

type Block =
  | { kind: "p"; text: string }
  | { kind: "h"; text: string }
  | { kind: "ul" | "ol"; items: string[] };

const UL = /^\s*[-*•]\s+/;
const OL = /^\s*\d+[.)]\s+/;

export function parseBlocks(md: string): Block[] {
  const blocks: Block[] = [];
  let para: string[] = [];
  let list: { kind: "ul" | "ol"; items: string[] } | null = null;
  const flush = () => {
    if (para.length) blocks.push({ kind: "p", text: para.join(" ") });
    if (list) blocks.push(list);
    para = [];
    list = null;
  };
  for (const raw of md.replace(/\r/g, "").split("\n")) {
    const line = raw.trimEnd();
    if (!line.trim()) {
      flush();
    } else if (/^#{1,6}\s+/.test(line)) {
      flush();
      blocks.push({ kind: "h", text: line.replace(/^#{1,6}\s+/, "") });
    } else if (UL.test(line) || OL.test(line)) {
      const kind = UL.test(line) ? "ul" : "ol";
      if (para.length || (list && list.kind !== kind)) flush();
      list ??= { kind, items: [] };
      list.items.push(line.replace(kind === "ul" ? UL : OL, ""));
    } else if (list && /^\s{2,}/.test(raw)) {
      list.items[list.items.length - 1] += ` ${line.trim()}`;
    } else {
      if (list) flush();
      para.push(line.trim());
    }
  }
  flush();
  return blocks;
}

const INLINE = /(\*\*[^*]+\*\*|__[^_]+__|\*[^*\s][^*]*\*|_[^_\s][^_]*_|`[^`]+`|\[\d+(?:\s*,\s*\d+)*\])/g;

export function renderInline(text: string, marker: MarkerRenderer, keyBase: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let n = 0;
  for (const m of text.matchAll(INLINE)) {
    const tok = m[0];
    const at = m.index;
    let before = text.slice(last, at);
    const key = `${keyBase}.${n++}`;
    if (tok.startsWith("[")) {
      // A marker hangs on the word before it: no space, and it must not wrap to the next line alone.
      before = before.replace(/\s+$/, "");
      if (before) out.push(before);
      tok
        .slice(1, -1)
        .split(",")
        .forEach((id, i) => out.push(marker(id.trim(), `${key}.${i}`)));
    } else {
      if (before) out.push(before);
      if (tok.startsWith("**") || tok.startsWith("__")) out.push(<strong key={key}>{tok.slice(2, -2)}</strong>);
      else if (tok.startsWith("`")) out.push(<code key={key}>{tok.slice(1, -1)}</code>);
      else out.push(<em key={key}>{tok.slice(1, -1)}</em>);
    }
    last = at + tok.length;
  }
  const rest = text.slice(last);
  if (rest) out.push(rest);
  return out;
}

export function Markdown({ source, marker }: { source: string; marker: MarkerRenderer }) {
  return (
    <>
      {parseBlocks(source).map((b, i) => {
        const key = `b${i}`;
        if (b.kind === "p") return <p key={key}>{renderInline(b.text, marker, key)}</p>;
        if (b.kind === "h") return <h3 key={key}>{renderInline(b.text, marker, key)}</h3>;
        const List = b.kind;
        return (
          <List key={key}>
            {b.items.map((item, j) => (
              <li key={j}>{renderInline(item, marker, `${key}.${j}`)}</li>
            ))}
          </List>
        );
      })}
    </>
  );
}
