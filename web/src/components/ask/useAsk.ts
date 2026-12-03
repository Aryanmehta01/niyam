"use client";

import { useEffect, useReducer, useRef, useState } from "react";
import { NoRecordingError } from "@/lib/api/client";
import { useApi } from "@/lib/api/context";
import type { Answer, AskEvent, AskRecordingIndex, Hit, HitLite, RetrievalConfig, StageName } from "@/lib/api/types";

export const STAGES_FOR: Record<RetrievalConfig, StageName[]> = {
  dense: ["dense"],
  bm25: ["bm25"],
  hybrid: ["bm25", "dense", "fused"],
  hybrid_rerank: ["bm25", "dense", "fused", "reranked"],
};

export interface StageData {
  hits: HitLite[];
  ms: number;
}

export type AskPhase = "idle" | "connecting" | "retrieving" | "generating" | "done" | "error" | "no_recording";

export interface AskState {
  /** Increments for every request, so views can key animations to a run. */
  run: number;
  phase: AskPhase;
  question: string;
  config: RetrievalConfig;
  stages: Partial<Record<StageName, StageData>>;
  /** Stages in the order the server sent them. */
  arrived: StageName[];
  context: Hit[] | null;
  /** Text streamed so far. Unverified until `final` replaces it. */
  draft: string;
  final: Answer | null;
  error: string | null;
  recorded: AskRecordingIndex["questions"];
}

type Action =
  | { type: "start"; question: string; config: RetrievalConfig }
  | { type: "reset" }
  | { type: "event"; run: number; ev: AskEvent }
  | { type: "fail"; run: number; message: string }
  | { type: "no_recording"; run: number; recorded: AskRecordingIndex["questions"] }
  | { type: "closed"; run: number };

const INITIAL: AskState = {
  run: 0,
  phase: "idle",
  question: "",
  config: "hybrid_rerank",
  stages: {},
  arrived: [],
  context: null,
  draft: "",
  final: null,
  error: null,
  recorded: [],
};

function reduce(state: AskState, action: Action): AskState {
  switch (action.type) {
    case "start":
      return { ...INITIAL, run: state.run + 1, phase: "connecting", question: action.question, config: action.config };
    case "reset":
      return { ...INITIAL, run: state.run + 1 };
    case "fail":
      return action.run === state.run ? { ...state, phase: "error", error: action.message } : state;
    case "no_recording":
      return action.run === state.run ? { ...state, phase: "no_recording", recorded: action.recorded } : state;
    case "closed":
      // The stream ended without a `final` event: say so rather than spin forever.
      if (action.run !== state.run || state.phase === "done" || state.phase === "error") return state;
      return { ...state, phase: "error", error: "The stream ended before the answer was complete." };
    case "event": {
      if (action.run !== state.run) return state;
      const { ev } = action;
      switch (ev.event) {
        case "stage":
          return {
            ...state,
            phase: "retrieving",
            stages: { ...state.stages, [ev.data.name]: { hits: ev.data.hits, ms: ev.data.ms } },
            arrived: state.arrived.includes(ev.data.name) ? state.arrived : [...state.arrived, ev.data.name],
          };
        case "context":
          return { ...state, phase: "generating", context: ev.data.chunks };
        case "token":
          return { ...state, phase: "generating", draft: state.draft + ev.data.text };
        case "final":
          return { ...state, phase: "done", final: ev.data };
        case "error":
          return { ...state, phase: "error", error: ev.data.message };
      }
    }
  }
}

/** Runs `/api/ask` for the given question and config, aborting the previous request when either changes. */
export function useAsk(question: string, config: RetrievalConfig, nonce: number, entity: string | null = null): AskState {
  const { api } = useApi();
  const [state, dispatch] = useReducer(reduce, INITIAL);
  const runRef = useRef(0);

  useEffect(() => {
    const q = question.trim();
    runRef.current += 1;
    const run = runRef.current;
    if (!q) {
      dispatch({ type: "reset" });
      return;
    }
    dispatch({ type: "start", question: q, config });
    if (!api) return; // still locating the API; this effect re-runs when it is known
    const ctl = new AbortController();
    void (async () => {
      try {
        for await (const ev of api.ask(entity ? { question: q, config, filters: { entity } } : { question: q, config }, ctl.signal)) {
          if (ctl.signal.aborted) return;
          dispatch({ type: "event", run, ev });
        }
        if (!ctl.signal.aborted) dispatch({ type: "closed", run });
      } catch (err) {
        if (ctl.signal.aborted) return;
        if (err instanceof NoRecordingError) dispatch({ type: "no_recording", run, recorded: err.available });
        else dispatch({ type: "fail", run, message: err instanceof Error ? err.message : "The request failed." });
      }
    })();
    return () => ctl.abort();
  }, [api, question, config, nonce, entity]);

  return state;
}

/**
 * The retrieval stages can all arrive within a few milliseconds of each other. The figure is only
 * an explanation if you can watch it, so stages are released to the view one at a time with a
 * minimum gap. Answer tokens are never held back: only the drawing is paced.
 */
export function useReveal(state: AskState, reduced: boolean): { shown: StageName[]; contextShown: boolean } {
  const [progress, setProgress] = useState({ run: state.run, n: 0, context: false });
  const lastAt = useRef(0);
  const current = progress.run === state.run ? progress : { run: state.run, n: 0, context: false };
  const haveContext = state.context != null || state.final != null;

  useEffect(() => {
    const { n, context } = current;
    const nextStage = n < state.arrived.length;
    const nextContext = !nextStage && haveContext && !context;
    if (!nextStage && !nextContext) return;
    const last = state.arrived[n - 1];
    const gap = reduced || n === 0 ? 0 : nextContext ? 1150 : last === "bm25" ? 420 : last === "dense" ? 950 : 1500;
    const wait = Math.max(0, lastAt.current + gap - performance.now());
    const t = setTimeout(() => {
      lastAt.current = performance.now();
      setProgress({ run: state.run, n: nextStage ? n + 1 : n, context: nextContext ? true : context });
    }, wait);
    return () => clearTimeout(t);
    // `current` is derived from `progress` and `state.run`; listing its fields keeps the effect precise.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [current.n, current.context, state.run, state.arrived.length, haveContext, reduced]);

  return { shown: state.arrived.slice(0, current.n), contextShown: current.context };
}
