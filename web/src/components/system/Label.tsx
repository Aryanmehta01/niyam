import type { ReactNode } from "react";
import { cx } from "@/lib/format";
import styles from "./Label.module.css";

/** Section marker: a numbered folio and a mono caption on a hairline, the way a gazette numbers its parts. */
export function Folio({ n, children, className, tone = "paper" }: { n: string; children: ReactNode; className?: string; tone?: "paper" | "night" }) {
  return (
    <div className={cx(styles.folio, tone === "night" && styles.night, className)}>
      <span className={styles.n}>{n}</span>
      <span className={styles.text}>{children}</span>
    </div>
  );
}
