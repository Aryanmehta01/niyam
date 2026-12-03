"use client";

import type { ReactNode } from "react";
import { useApi } from "@/lib/api/context";
import { cx } from "@/lib/format";
import styles from "./Specimen.module.css";

/**
 * In sample-data mode every figure drawn from fixtures is overprinted SPECIMEN, the way a
 * central bank voids a sample note. Nothing is rendered when the data is live.
 */
export function Specimen({ children, className, size = "md" }: { children: ReactNode; className?: string; size?: "sm" | "md" | "lg" }) {
  const { connection } = useApi();
  return (
    <div className={cx(styles.host, className)}>
      {children}
      {connection === "sample" && (
        <span className={cx(styles.over, styles[size])}>
          <span aria-hidden>Specimen</span>
          <span className="sr">Placeholder sample data, not a real result.</span>
        </span>
      )}
    </div>
  );
}

/** Inline form, for a line of text or a table caption. */
export function SpecimenTag({ className }: { className?: string }) {
  const { connection } = useApi();
  if (connection !== "sample") return null;
  return (
    <span className={cx(styles.tag, className)}>
      Specimen<span className="sr">: placeholder sample data, not a real result</span>
    </span>
  );
}
