import { cx } from "@/lib/format";
import styles from "./Rule.module.css";

/** Hairline, double rule, or a ledger rule with tick marks. Decorative: hidden from assistive tech. */
export function Rule({ kind = "hair", className }: { kind?: "hair" | "double" | "ticks"; className?: string }) {
  return <div className={cx(styles.rule, styles[kind], className)} aria-hidden />;
}
