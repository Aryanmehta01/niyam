import type { CSSProperties } from "react";
import { Glyph } from "@/components/system/Glyph";
import styles from "./Cells.module.css";

/** The engraved fill: the nearer the top the gold passage ranked, the closer the lines are cut. */
function pitch(rank: number): string {
  return `${(2 + (rank - 1) * 1.25).toFixed(2)}px`;
}

export function RankCell({ rank }: { rank: number | null }) {
  if (rank == null) {
    return (
      <span className={styles.miss}>
        miss<span className="sr">: gold passage not retrieved</span>
      </span>
    );
  }
  return (
    <span className={styles.rank} data-top={rank <= 5 ? "" : undefined} style={{ "--pitch": pitch(rank) } as CSSProperties}>
      <span className="sr">rank </span>
      <b>{rank}</b>
    </span>
  );
}

export function AbstainCell({ abstained }: { abstained: boolean | null }) {
  if (abstained == null) {
    return (
      <span className={styles.none}>
        <span aria-hidden>{"—"}</span>
        <span className="sr">no answer generated</span>
      </span>
    );
  }
  return abstained ? (
    <span className={styles.refused}>
      <Glyph name="check" size={10} /> refused
    </span>
  ) : (
    <span className={styles.answered}>
      <Glyph name="cross" size={10} /> answered
    </span>
  );
}
