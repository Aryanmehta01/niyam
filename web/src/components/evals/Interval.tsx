import type { CSSProperties } from "react";
import { cx } from "@/lib/format";
import styles from "./Interval.module.css";

/**
 * A ruled scale from zero to `max` with the interval laid on it and a tick at the point estimate.
 * With no interval it is just the tick, or with `bar` a bar from zero (for quantities, not estimates).
 * Decorative: the same numbers are always printed next to it.
 */
export function Interval({ value, lo, hi, max = 1, bar = false, className }: { value: number; lo?: number | null; hi?: number | null; max?: number; bar?: boolean; className?: string }) {
  const f = (v: number) => `${Math.max(0, Math.min(1, v / max)) * 100}%`;
  const has = lo != null && hi != null;
  const style = {
    "--v": f(value),
    "--lo": f(has ? lo : 0),
    "--w": f(has ? hi - lo : bar ? value : 0),
  } as CSSProperties;
  return (
    <span className={cx(styles.scale, !has && bar && styles.bar, className)} style={style} aria-hidden>
      <i className={styles.span} />
      <i className={styles.tick} />
    </span>
  );
}
