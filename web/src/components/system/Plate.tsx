import type { ComponentProps, ElementType, ReactNode } from "react";
import { cx } from "@/lib/format";
import styles from "./Plate.module.css";

type Props<T extends ElementType> = {
  as?: T;
  tone?: "paper" | "night" | "seal";
  /** Small engraved caption set into the top rule, like the legend on a bond. */
  legend?: ReactNode;
  /** Right-hand counterpart of the legend: a serial, a count, a status. */
  serial?: ReactNode;
  flush?: boolean;
  children?: ReactNode;
} & Omit<ComponentProps<T>, "as" | "children">;

function Corner({ at }: { at: "tl" | "tr" | "bl" | "br" }) {
  return (
    <svg className={cx(styles.corner, styles[at])} width="15" height="15" viewBox="0 0 15 15" aria-hidden focusable="false">
      <rect className={styles.cornerMask} x="0" y="0" width="15" height="15" />
      <path d="M0.5 15V0.5H15" />
      <path d="M4.5 15V9A4.5 4.5 0 0 1 9 4.5H15" />
      <path d="M0.5 7.5A7 7 0 0 0 7.5 0.5" />
      <rect className={styles.cornerDot} x="6.4" y="6.4" width="2.2" height="2.2" transform="rotate(45 7.5 7.5)" />
    </svg>
  );
}

/**
 * The "plate": a double-rule intaglio border with drawn corner ornaments.
 * Used for anything the product vouches for: an answer, a source, an abstention, a headline number.
 */
export function Plate<T extends ElementType = "div">({ as, tone = "paper", legend, serial, flush, className, children, ...rest }: Props<T>) {
  const Tag: ElementType = as ?? "div";
  return (
    <Tag className={cx(styles.plate, styles[tone], flush && styles.flush, className)} {...rest}>
      <Corner at="tl" />
      <Corner at="tr" />
      <Corner at="bl" />
      <Corner at="br" />
      {(legend || serial) && (
        <div className={styles.head}>
          {legend && <span className={styles.legend}>{legend}</span>}
          {serial && <span className={styles.serial}>{serial}</span>}
        </div>
      )}
      {children}
    </Tag>
  );
}
