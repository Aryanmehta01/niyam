"use client";

import type { CSSProperties } from "react";
import { CONFIG_LABEL } from "@/lib/api/normalise";
import type { EvalRun, RetrievalConfig } from "@/lib/api/types";
import { int, ms } from "@/lib/format";
import styles from "./Latency.module.css";
import { niceCeil } from "./shared";
import { useInView } from "./useInView";

/** p50 and p95 per configuration, all on one scale so the cost of the reranker is seen at its real size. */
export function Latency({ run, configs }: { run: EvalRun; configs: RetrievalConfig[] }) {
  const [ref, seen] = useInView<HTMLDivElement>(0.3);
  const rows = configs.map((c) => {
    const l = run.configs[c]?.latency_ms;
    return { c, p50: l?.p50 ?? null, p95: l?.p95 ?? null, n: l?.n ?? null };
  });
  const top = Math.max(0, ...rows.map((r) => Math.max(r.p50 ?? 0, r.p95 ?? 0)));
  if (top <= 0) return <p className={styles.empty}>This run stores no latency figures.</p>;
  const max = niceCeil(top);
  const share = (v: number | null) => `${((v ?? 0) / max) * 100}%`;
  const ns = [...new Set(rows.map((r) => r.n).filter((n): n is number => n != null))];
  const ticks = [0, 0.25, 0.5, 0.75, 1];

  return (
    <div ref={ref} className={styles.latency} data-in={seen ? "true" : "false"}>
      <ul className={styles.rows}>
        {rows.map((r, i) => (
          <li key={r.c} className={styles.row} style={{ "--d": `${i * 90}ms` } as CSSProperties}>
            <p className={styles.name}>
              <span>{r.c}</span>
              {CONFIG_LABEL[r.c]}
            </p>
            <p className={styles.values}>
              <span>
                <small>p50</small> {ms(r.p50)}
              </span>
              <span>
                <small>p95</small> {ms(r.p95)}
              </span>
            </p>
            <div className={styles.track} aria-hidden>
              {r.p95 != null && <i className={styles.p95} style={{ width: share(r.p95) }} />}
              {r.p50 != null && <i className={styles.p50} style={{ width: share(r.p50) }} />}
            </div>
          </li>
        ))}
      </ul>
      <div className={styles.axis} aria-hidden>
        {ticks.map((t) => (
          <span key={t} style={{ left: `${t * 100}%` }}>
            {ms(max * t)}
          </span>
        ))}
      </div>
      <p className={styles.key} aria-hidden>
        <span>
          <i className={styles.keyP50} /> to the median
        </span>
        <span>
          <i className={styles.keyP95} /> on to the 95th percentile
        </span>
      </p>
      <p className={styles.note}>
        {ns.length > 0 && `Timed over ${ns.map((n) => int(n)).join(" or ")} requests per configuration: at that count p95 is set by the slowest one or two. `}
        Generation time is not included.
      </p>
    </div>
  );
}
