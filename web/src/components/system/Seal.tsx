import { useId } from "react";
import { cx } from "@/lib/format";
import styles from "./Seal.module.css";

/** A struck stamp: lettering on a ring around a short word. Vermilion by default, green when it certifies. */
export function Seal({ ring, word, tone = "seal", size = 64, className }: { ring: string; word: string; tone?: "seal" | "verify"; size?: number; className?: string }) {
  const id = useId();
  const text = `${ring} · ${ring} · `;
  return (
    <svg className={cx(styles.seal, styles[tone], className)} width={size} height={size} viewBox="0 0 64 64" aria-hidden focusable="false">
      <defs>
        <path id={id} d="M32 32m-23.5 0a23.5 23.5 0 1 1 47 0a23.5 23.5 0 1 1 -47 0" />
      </defs>
      <circle cx="32" cy="32" r="30.5" className={styles.heavy} />
      <circle cx="32" cy="32" r="28" />
      <circle cx="32" cy="32" r="18.5" />
      <text className={styles.ring}>
        <textPath href={`#${id}`} textLength="146" lengthAdjust="spacing">
          {text}
        </textPath>
      </text>
      <text x="32" y="35.2" textAnchor="middle" className={styles.word}>
        {word}
      </text>
    </svg>
  );
}
