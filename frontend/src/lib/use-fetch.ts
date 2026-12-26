"use client";

import { addTransitionType, startTransition, useEffect, useRef, useState } from "react";
import type { Fetched } from "@/lib/api";
import { forget, recall, startRead } from "@/lib/recall";

// Client-side wrapper over the existing api.ts fetchers ({ data, source }
// envelope). api.ts is frozen — this hook only consumes it.

export type FetchState<T> =
  /** `last` is what was on screen before a refetch, for parts that would otherwise blink on every filter change. */
  | { status: "loading"; last?: T }
  | { status: "live"; data: T }
  | { status: "error"; error: Error; retry: () => void };

/** A page's first answer replaces its outline: the shell dissolves one into the other (app-shell.tsx). */
export function arrive(show: () => void): void {
  if (!("startViewTransition" in document)) return show(); // this browser cannot, so nothing to wait for
  startTransition(() => {
    addTransitionType("arrive");
    show();
  });
}

/** Drives a `Fetched<T>` fetcher through loading → live/error. `retry`
 *  re-runs the fetcher; a generation counter ignores out-of-date resolutions
 *  (StrictMode double-invoke, rapid dep changes).
 *
 *  There is no "demo" state. Fetchers used to fall back to bundled fixtures and tag the
 *  result `source: "demo"`, which this hook mapped straight to an error — so the fixture
 *  was built, then discarded, on every failure. Fetchers now throw and the fixtures are
 *  gone; the only paths are live data, a skeleton, or error+retry.
 *
 *  With a `name`, a page opened again shows what it last showed (lib/recall.ts) while the fresh read runs,
 *  then changes only if the answer did. A read that fails still ends in the error state. */
export function useFetch<T>(fn: () => Promise<Fetched<T>>, deps: React.DependencyList = [], name?: string): FetchState<T> {
  const key = name && JSON.stringify([name, ...deps]);
  const [state, setState] = useState<FetchState<T>>(() => {
    const data = recall<T>(key);
    return data === undefined ? { status: "loading" } : { status: "live", data };
  });
  const [generation, setGeneration] = useState(0);
  const drawn = useRef(state.status === "live"); // a filter or a refresh then changes in place

  useEffect(() => {
    let stale = false;
    const load = async () => {
      const shown = recall<T>(key);
      setState((s) =>
        shown === undefined ? { status: "loading", last: s.status === "live" ? s.data : s.status === "loading" ? s.last : undefined }
        : s.status === "live" && s.data === shown ? s
        : { status: "live", data: shown });
      const keep = startRead(key);
      try {
        let { data } = await fn();
        // The same answer keeps its identity, so a graph or a chart does not draw itself again.
        if (shown !== undefined && JSON.stringify(shown) === JSON.stringify(data)) data = shown;
        keep(data);
        if (!stale) {
          // A resolved fetcher is live by construction — the fixture-fallback branch it used
          // to guard against no longer exists (fetchers throw instead), and `DataSource` has
          // a single member so it cannot come back without a type error.
          const show = () => setState({ status: "live", data });
          if (drawn.current) show();
          else arrive(show);
          drawn.current = true;
        }
      } catch (e) {
        if (key) forget(key);
        if (!stale) {
          setState({
            status: "error",
            error: e instanceof Error ? e : new Error(String(e)),
            retry: () => setGeneration((g) => g + 1),
          });
        }
      }
    };
    void load();
    return () => {
      stale = true;
    };
    // `fn` is intentionally excluded: callers pass inline closures; `deps` is
    // the caller-declared dependency list (useEffect semantics).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [generation, ...deps]);

  return state;
}

/** For a page that is all one read: its data, the last data while a new filter loads, or nothing yet. A failed
 *  read goes to the shared error screen (`(app)/error.tsx`), whose Retry mounts the page again. */
export function shownOrThrow<T>(state: FetchState<T>): T | undefined {
  if (state.status === "error") throw state.error;
  return state.status === "live" ? state.data : state.last;
}
