"use client";

import { useRef, type KeyboardEvent } from "react";
import { CONFIG_BLURB, CONFIG_LABEL } from "@/lib/api/normalise";
import { RETRIEVAL_CONFIGS, type RetrievalConfig } from "@/lib/api/types";
import styles from "./ConfigSwitch.module.css";

/** The four retrieval configurations as a radio group. Arrow keys move, as the ARIA pattern expects. */
export function ConfigSwitch({ value, onChange }: { value: RetrievalConfig; onChange: (c: RetrievalConfig) => void }) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const onKey = (e: KeyboardEvent, i: number) => {
    const step = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const n = (i + step + RETRIEVAL_CONFIGS.length) % RETRIEVAL_CONFIGS.length;
    refs.current[n]?.focus();
    onChange(RETRIEVAL_CONFIGS[n] as RetrievalConfig);
  };
  return (
    <div className={styles.switch} role="radiogroup" aria-label="Retrieval configuration">
      {RETRIEVAL_CONFIGS.map((c, i) => (
        <button
          key={c}
          ref={(el) => {
            refs.current[i] = el;
          }}
          type="button"
          role="radio"
          aria-checked={value === c}
          tabIndex={value === c ? 0 : -1}
          className={styles.option}
          onClick={() => onChange(c)}
          onKeyDown={(e) => onKey(e, i)}
        >
          <span className={styles.code}>{c}</span>
          <span className={styles.name}>{CONFIG_LABEL[c]}</span>
          <span className={styles.blurb}>{CONFIG_BLURB[c]}</span>
        </button>
      ))}
    </div>
  );
}
