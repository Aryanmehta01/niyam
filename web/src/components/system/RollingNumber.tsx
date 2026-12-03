"use client";

import { useEffect, useRef, useState } from "react";
import { cx } from "@/lib/format";
import styles from "./RollingNumber.module.css";

const DIGITS = ["0", "1", "2", "3", "4", "5", "6", "7", "8", "9"];

/**
 * A counter that rolls each digit into place, like a numbering machine.
 * Takes the already formatted string so the caller controls precision and separators.
 * Rolls from zero the first time it scrolls into view, and from the old value when it changes.
 */
export function RollingNumber({ value, className, delay = 0 }: { value: string; className?: string; delay?: number }) {
  const ref = useRef<HTMLSpanElement>(null);
  const [armed, setArmed] = useState(false);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const io = new IntersectionObserver(
      ([e]) => {
        if (e?.isIntersecting) {
          setArmed(true);
          io.disconnect();
        }
      },
      { threshold: 0.4 },
    );
    io.observe(el);
    return () => io.disconnect();
  }, []);

  const chars = [...value];
  let digitIndex = chars.filter((c) => c >= "0" && c <= "9").length;

  return (
    <span ref={ref} className={cx(styles.num, className)} role="text" aria-label={value}>
      {chars.map((c, i) => {
        if (c < "0" || c > "9") {
          return (
            <span key={i} className={styles.sep} aria-hidden>
              {c}
            </span>
          );
        }
        digitIndex--;
        const d = Number(c);
        return (
          <span key={i} className={styles.cell} aria-hidden>
            <span
              className={styles.reel}
              style={{
                transform: `translateY(${armed ? -d * 10 : 0}%)`,
                transitionDelay: `${delay + digitIndex * 70}ms`,
              }}
            >
              {DIGITS.map((n) => (
                <span key={n}>{n}</span>
              ))}
            </span>
          </span>
        );
      })}
    </span>
  );
}
