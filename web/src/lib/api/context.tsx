"use client";

import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { API_BASE, liveApi, probe, sampleApi, type Api } from "./client";
import type { Health } from "./types";

export type Connection = "checking" | "live" | "sample";

interface ApiState {
  connection: Connection;
  /** Null while the first health probe is in flight, so nothing fetches from the wrong source. */
  api: Api | null;
  health: Health | null;
  base: string;
}

const Ctx = createContext<ApiState>({ connection: "checking", api: null, health: null, base: API_BASE });

/**
 * Decides once per page load whether the real API is there. `?sample=1` forces sample-data mode
 * (useful for screenshots and for reviewing the fixtures while the API is up).
 */
export function ApiProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<{ connection: Connection; health: Health | null }>({
    connection: "checking",
    health: null,
  });

  useEffect(() => {
    let alive = true;
    const sample = sampleApi();
    const toSample = () =>
      sample
        .health()
        .catch(() => null)
        .then((health) => alive && setState({ connection: "sample", health }));
    if (new URLSearchParams(window.location.search).get("sample") === "1") {
      void toSample();
    } else {
      void probe().then((health) => {
        if (!alive) return;
        if (health) setState({ connection: "live", health });
        else void toSample();
      });
    }
    return () => {
      alive = false;
    };
  }, []);

  const value = useMemo<ApiState>(
    () => ({
      connection: state.connection,
      health: state.health,
      base: API_BASE,
      api: state.connection === "live" ? liveApi() : state.connection === "sample" ? sampleApi() : null,
    }),
    [state],
  );

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useApi(): ApiState {
  return useContext(Ctx);
}

export type Resource<T> =
  | { status: "loading"; data: null; error: null }
  | { status: "ready"; data: T; error: null }
  | { status: "error"; data: null; error: string };

const LOADING = { status: "loading", data: null, error: null } as const;

/** Fetch-on-mount with abort. A change of `key` re-runs the fetch, as does the API being decided. */
export function useResource<T>(
  load: (api: Api, signal: AbortSignal) => Promise<T>,
  key: string | number = "",
): Resource<T> {
  const { api } = useApi();
  // A fresh token per set of inputs: a result is only shown if it belongs to the current request.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const token = useMemo(() => ({}), [api, key]);
  const [held, setHeld] = useState<{ token: object; res: Resource<T> } | null>(null);

  useEffect(() => {
    if (!api) return;
    const ctl = new AbortController();
    load(api, ctl.signal).then(
      (data) => !ctl.signal.aborted && setHeld({ token, res: { status: "ready", data, error: null } }),
      (err: unknown) => {
        if (ctl.signal.aborted) return;
        const error = err instanceof Error ? err.message : "Request failed.";
        setHeld({ token, res: { status: "error", data: null, error } });
      },
    );
    return () => ctl.abort();
    // `load` is an inline closure at every call site; `token` already changes with its inputs.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, token]);

  return held && held.token === token ? held.res : LOADING;
}
