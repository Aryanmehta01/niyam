"use client";

import { useEffect, useRef } from "react";
import { cx } from "@/lib/format";
import { GuillocheEngine, type GuillocheShape, type GuillocheState, type Palette } from "./engine";
import styles from "./Guilloche.module.css";

export type { GuillocheState } from "./engine";

interface Props {
  /** Any integer. `seedOf(question)` gives each question its own figure. */
  seed: number;
  state?: GuillocheState;
  shape?: GuillocheShape;
  tone?: "paper" | "night";
  className?: string;
  /** Described for assistive tech when the figure carries meaning; otherwise it is decorative. */
  label?: string;
}

function readPalette(el: HTMLElement, tone: "paper" | "night"): Palette {
  const css = getComputedStyle(el);
  const v = (name: string) => css.getPropertyValue(name).trim();
  return tone === "night"
    ? { a: v("--engrave-on-night"), b: v("--seal-on-night"), seal: v("--seal-on-night"), mute: v("--night-ink-3") }
    : { a: v("--engrave"), b: v("--seal"), seal: v("--seal"), mute: v("--ink-3") };
}

/**
 * Canvas host for the guilloche engine. Owns the frame loop and nothing else:
 * it runs only while on screen and in a moving state, at DPR <= 2, and stops once the figure rests.
 */
export function Guilloche({ seed, state = "idle", shape = "rosette", tone = "paper", className, label }: Props) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const engineRef = useRef<GuillocheEngine | null>(null);
  const wakeRef = useRef<() => void>(() => undefined);
  const latest = useRef({ seed, state });

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;

    const engine = new GuillocheEngine(ctx, shape, latest.current.seed, readPalette(canvas, tone));
    engine.setState(latest.current.state);
    engine.snap();
    engineRef.current = engine;

    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");
    let visible = false;
    let raf = 0;
    let last = 0;

    const size = () => {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = Math.round(rect.width);
      const h = Math.round(rect.height);
      if (!w || !h) return;
      if (canvas.width !== w * dpr || canvas.height !== h * dpr) {
        canvas.width = w * dpr;
        canvas.height = h * dpr;
      }
      engine.resize(w, h, dpr);
      engine.draw();
    };

    const frame = (now: number) => {
      raf = 0;
      const dt = Math.min(0.05, last ? (now - last) / 1000 : 0.016);
      last = now;
      engine.step(dt);
      engine.draw();
      if (visible && !engine.resting) raf = requestAnimationFrame(frame);
    };

    const wake = () => {
      if (reduce.matches) {
        engine.snap();
        engine.draw();
        return;
      }
      if (!raf && visible && !document.hidden) {
        last = 0;
        raf = requestAnimationFrame(frame);
      }
    };
    wakeRef.current = wake;

    const ro = new ResizeObserver(size);
    ro.observe(canvas);
    const io = new IntersectionObserver(
      ([entry]) => {
        visible = Boolean(entry?.isIntersecting);
        if (visible) wake();
        else if (raf) {
          cancelAnimationFrame(raf);
          raf = 0;
        }
      },
      { rootMargin: "80px" },
    );
    io.observe(canvas);
    document.addEventListener("visibilitychange", wake);
    reduce.addEventListener("change", wake);
    size();

    return () => {
      ro.disconnect();
      io.disconnect();
      document.removeEventListener("visibilitychange", wake);
      reduce.removeEventListener("change", wake);
      if (raf) cancelAnimationFrame(raf);
      engineRef.current = null;
    };
  }, [shape, tone]);

  useEffect(() => {
    latest.current = { seed, state };
    const engine = engineRef.current;
    if (!engine) return;
    engine.setSeed(seed);
    engine.setState(state);
    wakeRef.current();
  }, [seed, state]);

  return (
    <canvas
      ref={canvasRef}
      className={cx(styles.canvas, shape === "band" && styles.band, className)}
      data-state={state}
      {...(label ? { role: "img", "aria-label": label } : { "aria-hidden": true })}
    />
  );
}
