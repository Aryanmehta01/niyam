const INT = new Intl.NumberFormat("en-IN");

export function int(n: number | null | undefined): string {
  return n == null ? "—" : INT.format(Math.round(n));
}

/** 0.8312 -> "83.1" (percentage points, no sign). */
export function pct(n: number | null | undefined, digits = 1): string {
  return n == null ? "—" : (n * 100).toFixed(digits);
}

export function ratio(n: number | null | undefined, digits = 3): string {
  return n == null ? "—" : n.toFixed(digits);
}

export function ms(n: number | null | undefined): string {
  if (n == null) return "—";
  if (n >= 10_000) return `${(n / 1000).toFixed(1)} s`;
  if (n >= 1000) return `${(n / 1000).toFixed(2)} s`;
  if (n > 0 && n < 1) return "<1 ms";
  return `${Math.round(n)} ms`;
}

export function score(n: number): string {
  const a = Math.abs(n);
  if (a >= 100) return n.toFixed(0);
  if (a >= 10) return n.toFixed(1);
  if (a >= 1) return n.toFixed(2);
  return n.toFixed(3);
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** ISO date -> "14 Mar 2024". Parsed by hand so the server and the browser never disagree on time zones. */
export function date(iso: string | null | undefined): string {
  if (!iso) return "undated";
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!m) return iso;
  return `${Number(m[3])} ${MONTHS[Number(m[2]) - 1] ?? m[2]} ${m[1]}`;
}

export function dateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/.exec(iso);
  if (!m) return date(iso);
  return `${date(iso)}, ${m[4]}:${m[5]} UTC`;
}

const SOURCE: Record<string, string> = {
  master_direction: "Master Direction",
  master_circular: "Master Circular",
  notification: "Notification",
  faq: "FAQ",
};

export function sourceType(t: string | null | undefined): string {
  if (!t) return "Document";
  return SOURCE[t] ?? t.replace(/_/g, " ");
}

export function chunkRef(id: number): string {
  return `C${String(id).padStart(5, "0")}`;
}

export function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}
