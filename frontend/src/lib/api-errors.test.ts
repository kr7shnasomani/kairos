import { afterEach, describe, expect, it, vi } from "vitest";

// Red team 2026-11-30: errors read "/search/synthesize/stream → HTTP 429", an API path shown to
// plant users. They now carry the server's own detail, keeping an "(HTTP NNN)" suffix that
// callers branch on.
describe("API errors", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  it("uses the server's detail, keeps the status, and no API path leaks into the message", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: "The demo has reached its hourly limit for AI-backed actions. Try again later." }), { status: 429 })));
    const { getDocument, errorStatus, ApiError } = await import("./api");
    const err = await getDocument("DOC-1").catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.message).toBe("The demo has reached its hourly limit for AI-backed actions. Try again later (HTTP 429)");
    expect(err.message).not.toMatch(/\/documents/);
    expect(errorStatus(err)).toBe(429);
  });

  it("falls back to a plain sentence, and isNotFound still recognises a 404", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("not json", { status: 404 })));
    const { getDocument, isNotFound } = await import("./api");
    const err = await getDocument("DOC-1").catch((e) => e);
    expect(err.message).toBe("Not found (HTTP 404)");
    expect(isNotFound(err)).toBe(true);
    // Old-format messages from mocks and older call sites are still read.
    expect(isNotFound(new Error("/documents/X → HTTP 404"))).toBe(true);
  });
});
