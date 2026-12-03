import Link from "next/link";
import styles from "./Wordmark.module.css";

/** नियम is the mark; "Niyam" is its transliteration. `lang` lets screen readers pronounce each correctly. */
export function Wordmark() {
  return (
    <Link href="/" className={styles.mark} aria-label="Niyam, home">
      <span className={styles.deva} lang="hi" aria-hidden>
        नियम
      </span>
      <span className={styles.latin} aria-hidden>
        Niyam
      </span>
    </Link>
  );
}
