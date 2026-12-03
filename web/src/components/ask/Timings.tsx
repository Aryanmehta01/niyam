import type { Answer } from "@/lib/api/types";
import { int, ms } from "@/lib/format";
import styles from "./Timings.module.css";

const ROWS: { key: "bm25" | "dense" | "fuse" | "rerank" | "generate"; label: string }[] = [
  { key: "bm25", label: "BM25" },
  { key: "dense", label: "Dense" },
  { key: "fuse", label: "Fuse" },
  { key: "rerank", label: "Rerank" },
  { key: "generate", label: "Generate" },
];

/** Where the time went, from `Answer.timings_ms`. One linear scale, so the bars can be compared. */
export function Timings({ answer }: { answer: Answer }) {
  const t = answer.timings_ms;
  const rows = ROWS.filter((r) => (t[r.key] ?? 0) > 0);
  const total = t.total ?? rows.reduce((s, r) => s + (t[r.key] ?? 0), 0);
  const max = Math.max(1, ...rows.map((r) => t[r.key] ?? 0));
  return (
    <section className={styles.timings} aria-label="Timings">
      <header className={styles.head}>
        <h3 className={styles.title}>Timings</h3>
        <p className={styles.total}>
          <span className="tnum">{ms(total)}</span> total
        </p>
      </header>
      <dl className={styles.rows}>
        {rows.map((r) => {
          const v = t[r.key] ?? 0;
          return (
            <div key={r.key} className={styles.row}>
              <dt>{r.label}</dt>
              <dd>
                <span className={styles.track}>
                  <span className={styles.bar} style={{ transform: `scaleX(${Math.max(0.004, v / max)})` }} />
                </span>
                <span className={styles.value}>{ms(v)}</span>
              </dd>
            </div>
          );
        })}
      </dl>
      <p className={styles.usage}>
        {answer.model} · {int(answer.usage.input_tokens)} tokens in · {int(answer.usage.output_tokens)} out
      </p>
    </section>
  );
}
