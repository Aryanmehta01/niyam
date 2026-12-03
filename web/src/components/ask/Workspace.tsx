"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useMemo, useRef, useState } from "react";
import { Guilloche, type GuillocheState } from "@/components/guilloche/Guilloche";
import { Folio } from "@/components/system/Label";
import { SpecimenTag } from "@/components/system/Specimen";
import { Glyph } from "@/components/system/Glyph";
import { useApi, useResource } from "@/lib/api/context";
import { RETRIEVAL_CONFIGS, type Citation, type RetrievalConfig } from "@/lib/api/types";
import { seedOf, serialOf } from "@/lib/hash";
import { useReducedMotion } from "@/lib/hooks/useReducedMotion";
import { AnswerPanel } from "./AnswerPanel";
import { CitationThread } from "./CitationThread";
import { ConfigSwitch } from "./ConfigSwitch";
import { QuestionBar } from "./QuestionBar";
import { Race } from "./Race";
import { SourceViewer } from "./SourceViewer";
import { Timings } from "./Timings";
import { STAGES_FOR, useAsk, useReveal } from "./useAsk";
import styles from "./Workspace.module.css";

const DEFAULT_CONFIG: RetrievalConfig = "hybrid_rerank";

/** Questions, not claims: suggestions for a first query when the live API is up. */
const EXAMPLES = [
  "What is the minimum tenor of a term deposit?",
  "How often must a bank update KYC for a high-risk customer?",
  "What is the cooling-off period for a digital loan?",
];

function parseConfig(v: string | null): RetrievalConfig {
  return (RETRIEVAL_CONFIGS as readonly string[]).includes(v ?? "") ? (v as RetrievalConfig) : DEFAULT_CONFIG;
}

interface Pin {
  run: number;
  chunk: number;
  marker: string | null;
}

export function Workspace() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const question = (params.get("q") ?? "").trim();
  const config = parseConfig(params.get("config"));
  const forceSample = params.get("sample") === "1";

  const { connection } = useApi();
  const reduced = useReducedMotion();
  const [nonce, setNonce] = useState(0);
  const entity = params.get("entity")?.trim() || null;
  const state = useAsk(question, config, nonce, connection === "sample" ? null : entity);
  const entities = useResource((api, signal) => api.entities(signal).catch(() => ({ items: [], without_entity: 0 })));
  const entityItems = entities.data?.items ?? [];
  const { shown, contextShown } = useReveal(state, reduced);

  const [hoverChunk, setHoverChunk] = useState<number | null>(null);
  const [hoverCite, setHoverCite] = useState<Citation | null>(null);
  const [pinState, setPin] = useState<Pin | null>(null);
  const pin = pinState && pinState.run === state.run ? pinState : null;

  const rootRef = useRef<HTMLDivElement>(null);
  const viewerRef = useRef<HTMLElement>(null);

  const recorded = useResource((api, signal) => api.recordedQuestions(signal));
  const suggestions = connection === "sample" ? (recorded.data ?? []).map((r) => r.question) : connection === "live" ? EXAMPLES : [];

  const href = useCallback(
    (q: string, c: RetrievalConfig = config, e: string | null = entity) => {
      const p = new URLSearchParams();
      if (q) p.set("q", q);
      if (c !== DEFAULT_CONFIG) p.set("config", c);
      if (e) p.set("entity", e);
      if (forceSample) p.set("sample", "1");
      const qs = p.toString();
      return qs ? `${pathname}?${qs}` : pathname;
    },
    [config, entity, forceSample, pathname],
  );

  const ask = (q: string) => {
    if (q === question) setNonce((n) => n + 1);
    else router.push(href(q), { scroll: false });
  };
  const setConfig = (c: RetrievalConfig) => c !== config && router.replace(href(question, c), { scroll: false });

  const setEntity = (e: string | null) => e !== entity && router.replace(href(question, config, e), { scroll: false });

  const final = state.final;
  const citations = useMemo(() => final?.citations ?? [], [final]);
  const contextIds = useMemo(
    () => final?.context_chunk_ids ?? state.context?.map((c) => c.chunk_id) ?? [],
    [final, state.context],
  );
  const citedIds = useMemo(() => new Set(citations.map((c) => c.chunk_id)), [citations]);

  // The figure follows the pipeline as it is revealed, not as it arrives.
  const lanes = STAGES_FOR[config];
  const figure: GuillocheState = useMemo(() => {
    if (state.phase === "idle" || state.phase === "error" || state.phase === "no_recording") return "idle";
    const allShown = contextShown;
    if (final && allShown) return final.abstained ? "abstained" : "settled";
    if (shown.includes("fused") || (lanes.length === 1 && allShown)) return "fused";
    return "retrieving";
  }, [state.phase, final, contextShown, shown, lanes.length]);

  const busy = state.phase === "connecting" || state.phase === "retrieving" || state.phase === "generating";

  // What the thread and the viewer are attached to.
  const activeMarker = hoverCite ? String(hoverCite.marker) : (pin?.marker ?? null);
  const activeChunk = hoverCite?.chunk_id ?? hoverChunk;
  const viewerChunk = hoverCite?.chunk_id ?? pin?.chunk ?? citations[0]?.chunk_id ?? null;
  const viewerCitation =
    hoverCite ??
    (pin?.marker ? (citations.find((c) => String(c.marker) === pin.marker) ?? null) : pin ? null : (citations[0] ?? null));
  const viewerHit = useMemo(() => {
    if (viewerChunk == null) return null;
    const full = state.context?.find((h) => h.chunk_id === viewerChunk);
    if (full) return full;
    for (const s of Object.values(state.stages)) {
      const lite = s?.hits.find((h) => h.chunk_id === viewerChunk);
      if (lite) return lite;
    }
    return null;
  }, [viewerChunk, state.context, state.stages]);

  const bringViewerIntoView = () => {
    // On stacked layouts the viewer may be off screen: a tap should take you to what it opened.
    if (!window.matchMedia("(max-width: 1179px)").matches) return;
    requestAnimationFrame(() => viewerRef.current?.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "nearest" }));
  };

  const selectCite = (c: Citation) => {
    const marker = String(c.marker);
    if (pin?.marker === marker) {
      setPin(null);
      return;
    }
    setPin({ run: state.run, chunk: c.chunk_id, marker });
    bringViewerIntoView();
  };

  const selectChunk = (chunk: number) => {
    if (pin?.chunk === chunk && !pin.marker) {
      setPin(null);
      return;
    }
    const cite = citations.find((c) => c.chunk_id === chunk);
    setPin({ run: state.run, chunk, marker: cite ? String(cite.marker) : null });
    bringViewerIntoView();
  };

  const threadChunk = hoverCite?.chunk_id ?? (pin?.marker ? pin.chunk : null);
  const fromChip = useCallback(
    () => (activeMarker ? (rootRef.current?.querySelector<HTMLElement>(`.read [data-cite="${activeMarker}"]`) ?? null) : null),
    [activeMarker],
  );
  const toEnds = useCallback(() => {
    const root = rootRef.current;
    if (!root || threadChunk == null) return [];
    const lane = lanes[lanes.length - 1];
    return [root.querySelector<HTMLElement>(`[data-slip="${lane}:${threadChunk}"]`), viewerRef.current];
  }, [threadChunk, lanes]);

  const seed = seedOf(question || "niyam");
  const serial = serialOf(question || "niyam");

  return (
    <div className={styles.workspace} ref={rootRef}>
      <div className="wrap">
        <header className={styles.top}>
          <div className={styles.figure}>
            <Guilloche
              seed={seed}
              state={figure}
              label={question ? `Rosette for this question, serial ${serial}. State: ${figure}.` : undefined}
            />
            <p className={styles.serial}>
              <span>No.</span> {serial}
            </p>
          </div>
          <div className={styles.ask}>
            <h1 className="sr">Ask Niyam</h1>
            <QuestionBar value={question} busy={busy} autoFocus={!question} onAsk={ask} />
            {suggestions.length > 0 && (
              <div className={styles.suggest}>
                <span className={styles.suggestLabel}>{connection === "sample" ? "Recorded" : "Try"}</span>
                <ul>
                  {suggestions.map((q) => (
                    <li key={q}>
                      <Link href={href(q)} scroll={false} className={styles.suggestLink} aria-current={q === question ? "true" : undefined}>
                        {q}
                      </Link>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </header>

        {entityItems.length > 0 && (
          <label className={styles.entity}>
            <span className={styles.entityLabel}>Applies to</span>
            <span className={styles.entitySelect}>
              <select value={entity ?? ""} onChange={(e) => setEntity(e.target.value || null)}>
                <option value="">Any kind of regulated entity</option>
                {entity && !entityItems.some((i) => i.entity === entity) && <option value={entity}>{entity}</option>}
                {entityItems.map((i) => (
                  <option key={i.entity} value={i.entity}>
                    {i.entity} ({i.documents})
                  </option>
                ))}
              </select>
              <Glyph name="caret" size={11} className={styles.entityCaret} />
            </span>
            <span className={styles.entityNote}>
              {entity
                ? "Searching the documents addressed to this kind of entity, plus those addressed to none in particular."
                : "Many directions exist once per kind of entity, with near-identical wording. Pick one to stop the copies competing."}
            </span>
          </label>
        )}
        <ConfigSwitch value={config} onChange={setConfig} />

        <div className={styles.main}>
          <section className={styles.raceCol} aria-label="Retrieval">
            <Folio n="01" className={styles.folio}>
              Retrieval, as it ran <SpecimenTag />
            </Folio>
            <Race
              run={state.run}
              config={config}
              stages={state.stages}
              shown={shown}
              contextIds={contextIds}
              contextShown={contextShown}
              citedIds={citedIds}
              answered={!final?.abstained}
              active={activeChunk}
              pinned={pin?.chunk ?? null}
              reduced={reduced}
              busy={busy}
              onHover={setHoverChunk}
              onSelect={selectChunk}
            />
            <p className={styles.legend}>
              <span>
                <i className={styles.keyThread} /> same passage, lane to lane
              </span>
              <span>
                <i className={styles.keyBar} /> score, relative within the lane
              </span>
              <span>
                <i className={styles.keyStamp} /> given to the model
              </span>
            </p>
          </section>

          <div className={styles.side}>
            <Folio n="02" className={styles.folio}>
              Answer <SpecimenTag />
            </Folio>
            <AnswerPanel
              state={state}
              seed={seed}
              serial={serial}
              figure={figure}
              activeMarker={activeMarker}
              pinnedMarker={pin?.marker ?? null}
              onCiteHover={setHoverCite}
              onCiteSelect={selectCite}
              onSelectChunk={selectChunk}
              onRetry={() => setNonce((n) => n + 1)}
              askHref={href}
            />
            {state.phase !== "idle" && state.phase !== "no_recording" && (
              <>
                <Folio n="03" className={styles.folio}>
                  Source
                </Folio>
                <SourceViewer
                  ref={viewerRef}
                  chunkId={viewerChunk}
                  citation={viewerCitation}
                  hit={viewerHit}
                  pinned={pin != null}
                  onClose={() => setPin(null)}
                />
              </>
            )}
            {final && <Timings answer={final} />}
          </div>
        </div>
      </div>
      <CitationThread activeKey={activeMarker && threadChunk != null ? `${state.run}:${activeMarker}` : null} from={fromChip} to={toEnds} pinned={!hoverCite && pin?.marker != null} />
    </div>
  );
}
