"use client";

import { useEffect, useRef } from "react";
import styles from "./CitationThread.module.css";

interface Props {
  /** Changes whenever the thread should attach to a different citation; null hides it. */
  activeKey: string | null;
  /** The citation chip the thread starts from. */
  from: () => HTMLElement | null;
  /** Candidate ends, in order of preference. The first one that is on screen is used. */
  to: () => (HTMLElement | null)[];
  pinned: boolean;
}

function onScreen(r: DOMRect): boolean {
  return r.width > 0 && r.bottom > 70 && r.top < window.innerHeight - 8 && r.right > 0 && r.left < window.innerWidth;
}

/**
 * The citation thread: an engraved twisted pair drawn from a `[n]` chip to the slip (or, when the
 * slip is off screen, the source plate) it cites. A fixed overlay that follows scroll and resize.
 */
export function CitationThread({ activeKey, from, to, pinned }: Props) {
  const svgRef = useRef<SVGSVGElement>(null);
  const ends = useRef({ from, to });

  useEffect(() => {
    ends.current = { from, to };
  });

  useEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    const [a, b, core, n1, n2] = Array.from(svg.children) as [SVGPathElement, SVGPathElement, SVGPathElement, SVGRectElement, SVGRectElement];
    if (activeKey == null) {
      svg.style.opacity = "0";
      return;
    }
    let raf = 0;
    let lastKey = "";

    const draw = () => {
      raf = requestAnimationFrame(draw);
      const chip = ends.current.from();
      if (!chip) {
        svg.style.opacity = "0";
        lastKey = "";
        return;
      }
      const fr = chip.getBoundingClientRect();
      let tr: DOMRect | null = null;
      for (const el of ends.current.to()) {
        if (!el || !el.isConnected) continue;
        const r = el.getBoundingClientRect();
        if (onScreen(r)) {
          tr = r;
          break;
        }
      }
      if (!tr || !onScreen(fr)) {
        svg.style.opacity = "0";
        lastKey = "";
        return;
      }
      const key = `${fr.x | 0},${fr.y | 0},${tr.x | 0},${tr.y | 0},${tr.width | 0}`;
      if (key === lastKey) return;
      lastKey = key;
      svg.style.opacity = "1";

      // Leave the chip from the side facing the target; arrive at the target's nearest edge.
      const fx = fr.left + fr.width / 2;
      const fy = fr.top + fr.height / 2;
      const side = tr.right < fr.left ? "left" : tr.left > fr.right ? "right" : tr.top > fr.bottom ? "below" : "above";
      let x1 = fx, y1 = fy, x2 = 0, y2 = 0, c1x = 0, c1y = 0, c2x = 0, c2y = 0;
      if (side === "left" || side === "right") {
        const s = side === "left" ? -1 : 1;
        x1 = fx + (s * fr.width) / 2;
        x2 = side === "left" ? tr.right : tr.left;
        y2 = tr.top + tr.height / 2;
        const bend = Math.max(40, Math.abs(x2 - x1) * 0.5);
        c1x = x1 + s * bend; c1y = y1; c2x = x2 - s * bend; c2y = y2;
      } else {
        const s = side === "below" ? 1 : -1;
        y1 = fy + (s * fr.height) / 2;
        x2 = Math.min(Math.max(fx, tr.left + 24), tr.right - 24);
        y2 = side === "below" ? tr.top : tr.bottom;
        const bend = Math.max(24, Math.abs(y2 - y1) * 0.5);
        c1x = x1; c1y = y1 + s * bend; c2x = x2; c2y = y2 - s * bend;
      }

      // Sample the Bezier and wind two strands around it.
      const N = 72;
      const amp = 2.2;
      const length = Math.hypot(x2 - x1, y2 - y1);
      const turns = Math.max(3, Math.round(length / 26));
      let da = "", db = "", dc = "";
      for (let i = 0; i <= N; i++) {
        const t = i / N;
        const u = 1 - t;
        const px = u * u * u * x1 + 3 * u * u * t * c1x + 3 * u * t * t * c2x + t * t * t * x2;
        const py = u * u * u * y1 + 3 * u * u * t * c1y + 3 * u * t * t * c2y + t * t * t * y2;
        const dx = 3 * u * u * (c1x - x1) + 6 * u * t * (c2x - c1x) + 3 * t * t * (x2 - c2x);
        const dy = 3 * u * u * (c1y - y1) + 6 * u * t * (c2y - c1y) + 3 * t * t * (y2 - c2y);
        const len = Math.hypot(dx, dy) || 1;
        // Taper so both strands meet at the ends.
        const w = amp * Math.sin(Math.PI * t) ** 0.5 * Math.sin(t * turns * Math.PI * 2);
        const nx = (-dy / len) * w;
        const ny = (dx / len) * w;
        const cmd = i === 0 ? "M" : "L";
        da += `${cmd}${(px + nx).toFixed(1)} ${(py + ny).toFixed(1)}`;
        db += `${cmd}${(px - nx).toFixed(1)} ${(py - ny).toFixed(1)}`;
        dc += `${cmd}${px.toFixed(1)} ${py.toFixed(1)}`;
      }
      a.setAttribute("d", da);
      b.setAttribute("d", db);
      core.setAttribute("d", dc);
      n1.setAttribute("transform", `translate(${x1} ${y1}) rotate(45)`);
      n2.setAttribute("transform", `translate(${x2} ${y2}) rotate(45)`);
    };

    // Restart the draw-in whenever the thread is attached to a new chip.
    svg.classList.remove(styles.live as string);
    void svg.getBoundingClientRect();
    svg.classList.add(styles.live as string);
    raf = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(raf);
  }, [activeKey]);

  return (
    <svg ref={svgRef} className={styles.overlay} data-pinned={pinned || undefined} aria-hidden focusable="false">
      <path pathLength={1} className={styles.strand} />
      <path pathLength={1} className={styles.strand} />
      <path pathLength={1} className={styles.core} />
      <rect x={-2.5} y={-2.5} width={5} height={5} className={styles.node} />
      <rect x={-2.5} y={-2.5} width={5} height={5} className={styles.node} />
    </svg>
  );
}
