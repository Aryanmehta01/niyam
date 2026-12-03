"use client";

import { useApi } from "@/lib/api/context";
import styles from "./SampleBanner.module.css";

/**
 * Shown whenever the page is running on fixtures. Deliberately not dismissible:
 * nothing on screen is a real result, and that should stay in view.
 */
export function SampleBanner() {
  const { connection, base, health } = useApi();
  if (connection !== "sample") return null;
  const placeholder = !health || health.status === "sample";
  return (
    <aside className={styles.banner} aria-label="Sample-data mode">
      <div className="wrap">
        <p className={styles.line}>
          <strong className={styles.tag}>Sample data</strong>
          <span>
            The API at <code className={styles.code}>{base}</code> is not reachable, so this page is replaying files from{" "}
            <code className={styles.code}>public/samples/</code>.{" "}
            {placeholder
              ? "They are hand-written placeholders: specimen text and specimen numbers, not RBI wording and not measurements."
              : "They are recordings of real responses, not live results."}
          </span>
        </p>
      </div>
    </aside>
  );
}
