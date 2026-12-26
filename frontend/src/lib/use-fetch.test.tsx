import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Fetched } from "@/lib/api";
import { forget, recall, startRead } from "./recall";
import { useFetch } from "./use-fetch";

describe("useFetch state transitions", () => {
  it("starts loading, resolves live source to 'live'", async () => {
    const fn = () => Promise.resolve<Fetched<number>>({ data: 42, source: "live" });
    const { result } = renderHook(() => useFetch(fn));

    expect(result.current.status).toBe("loading");
    await waitFor(() => expect(result.current.status).toBe("live"));
    if (result.current.status !== "live") throw new Error("unreachable");
    expect(result.current.data).toBe(42);
  });

  // The old "maps a demo source to error" test is gone with the thing it described: fetchers
  // no longer return fixtures on failure, they throw, and `DataSource` has a single member so
  // a fallback cannot be reintroduced without a type error. The throw path is covered below.

  it("catches a throw as 'error'; retry re-runs the fetcher", async () => {
    let calls = 0;
    const fn = (): Promise<Fetched<string>> => {
      calls += 1;
      return calls === 1 ? Promise.reject(new Error("boom")) : Promise.resolve({ data: "ok", source: "live" });
    };
    const { result } = renderHook(() => useFetch(fn));

    await waitFor(() => expect(result.current.status).toBe("error"));
    const state = result.current;
    if (state.status !== "error") throw new Error("unreachable");
    expect(state.error.message).toBe("boom");

    act(() => state.retry());
    await waitFor(() => expect(result.current.status).toBe("live"));
    expect(calls).toBe(2);
  });

  it("keeps what was on screen as 'last' while new deps load, so a filter row does not blink", async () => {
    let release = () => {};
    const fn = (n: number) => () => n === 1
      ? Promise.resolve<Fetched<number>>({ data: 1, source: "live" })
      : new Promise<Fetched<number>>((r) => { release = () => r({ data: n, source: "live" }); });
    const { result, rerender } = renderHook(({ n }) => useFetch(fn(n), [n]), { initialProps: { n: 1 } });
    await waitFor(() => expect(result.current.status).toBe("live"));

    rerender({ n: 2 });
    expect(result.current).toEqual({ status: "loading", last: 1 });
    act(() => release());
    await waitFor(() => expect(result.current).toEqual({ status: "live", data: 2 }));
  });
});

describe("useFetch with a name: a page opened again", () => {
  beforeEach(() => forget());
  const answers = <T,>(...data: T[]) => {
    const fn = vi.fn<() => Promise<Fetched<T>>>();
    data.forEach((d) => fn.mockResolvedValueOnce({ data: d, source: "live" }));
    return fn;
  };
  /** One visit: open the page, wait for its answer, leave. */
  async function visit<T>(fn: () => Promise<Fetched<T>>) {
    const { result, unmount } = renderHook(() => useFetch(fn, [], "page"));
    await waitFor(() => expect(result.current.status).toBe("live"));
    await act(async () => {});
    unmount();
  }

  it("shows the last answer on its first frame, then the fresh one", async () => {
    const fn = answers(["old"], ["new"]);
    await visit(fn);
    const { result } = renderHook(() => useFetch(fn, [], "page"));
    expect(result.current).toEqual({ status: "live", data: ["old"] });
    await waitFor(() => expect(result.current).toEqual({ status: "live", data: ["new"] }));
  });

  it("keeps the same object when nothing changed, so charts and graphs do not redraw", async () => {
    const fn = answers(["same"], ["same"]);
    await visit(fn);
    const { result } = renderHook(() => useFetch(fn, [], "page"));
    const first = result.current.status === "live" && result.current.data;
    await waitFor(() => expect(fn).toHaveBeenCalledTimes(2));
    await act(async () => {});
    expect(result.current.status === "live" && result.current.data).toBe(first);
  });

  it("shows the error when the fresh read fails, and does not bring the old answer back", async () => {
    const fn = answers(["old"]);
    await visit(fn);
    fn.mockRejectedValue(new Error("boom"));
    const { result } = renderHook(() => useFetch(fn, [], "page"));
    await waitFor(() => expect(result.current.status).toBe("error"));
    expect(recall('["page"]')).toBeUndefined();
  });

  it("forgets everything on a write, including the answer to a read the write overtook", () => {
    startRead("queue")(["item"]);
    const slow = startRead("queue");
    forget();
    slow(["item"]);
    expect(recall("queue")).toBeUndefined();
  });

  it("forgets after five minutes", () => {
    vi.useFakeTimers();
    startRead("queue")(["item"]);
    vi.advanceTimersByTime(5 * 60_000 + 1);
    expect(recall("queue")).toBeUndefined();
    vi.useRealTimers();
  });
});
