/**
 * Finds a citation's quote inside the chunk text the same way the server verifies it:
 * case-insensitively, with runs of whitespace treated as one space and typographic quotes and
 * dashes folded. Returns offsets into the original text so the exact span can be underlined.
 */
function fold(ch: string): string {
  if (ch === "‘" || ch === "’") return "'";
  if (ch === "“" || ch === "”") return '"';
  if (ch === "–" || ch === "—") return "-";
  return ch.toLowerCase();
}

function normalise(text: string): { norm: string; map: number[] } {
  let norm = "";
  const map: number[] = [];
  let space = true; // swallow leading whitespace
  for (let i = 0; i < text.length; i++) {
    const ch = text[i] as string;
    if (/\s/.test(ch)) {
      if (!space) {
        norm += " ";
        map.push(i);
        space = true;
      }
    } else {
      norm += fold(ch);
      map.push(i);
      space = false;
    }
  }
  return { norm, map };
}

export function locateQuote(text: string, quote: string): { start: number; end: number } | null {
  const hay = normalise(text);
  const needle = normalise(quote).norm.trim();
  if (!needle) return null;
  const at = hay.norm.indexOf(needle);
  if (at === -1) return null;
  const start = hay.map[at];
  const last = hay.map[at + needle.length - 1];
  if (start == null || last == null) return null;
  return { start, end: last + 1 };
}
