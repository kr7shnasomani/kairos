import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// Regression: outside strict mode reads went out with no token, so the backend answered as its dev
// mock user — a field worker saw that user's inbox and their own brief 404'd.
describe("reads outside strict mode", () => {
  beforeEach(() => {
    vi.resetModules();
    delete process.env.NEXT_PUBLIC_AUTH_STRICT;
    localStorage.clear();
    document.cookie = "kairos-access=; Path=/; Max-Age=0";
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    localStorage.clear();
  });

  it("still sends the signed-in user's token", async () => {
    localStorage.setItem("kairos-token", "field-token");
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ briefs: [] }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    const { getBriefs } = await import("./api");
    await getBriefs();

    expect(fetchMock.mock.calls[0][1]).toEqual(expect.objectContaining({
      headers: expect.objectContaining({ Authorization: "Bearer field-token" }),
    }));
  });

  it("mirrors the token into the cookie server components read", async () => {
    const { storeSession } = await import("./api");
    storeSession("field-token");

    expect(document.cookie).toContain("kairos-access=field-token");
  });

  it("sends no Authorization header when nobody is signed in", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ briefs: [] }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    const { getBriefs } = await import("./api");
    await getBriefs();

    expect(fetchMock.mock.calls[0][1].headers).not.toHaveProperty("Authorization");
  });
});

describe("strict-auth reads", () => {
  beforeEach(() => {
    vi.resetModules();
    process.env.NEXT_PUBLIC_AUTH_STRICT = "true";
    localStorage.clear();
    localStorage.setItem("kairos-token", "access-token");
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    delete process.env.NEXT_PUBLIC_AUTH_STRICT;
    localStorage.clear();
  });

  it("attaches the access token to a protected GET", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ briefs: [] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const { getBriefs } = await import("./api");
    await getBriefs();

    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/briefs/"),
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: "Bearer access-token" }),
      }),
    );
  });

  it("refreshes once and retries a protected GET after a 401", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(null, { status: 401 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ access_token: "refreshed-token" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ briefs: [{ brief_id: "b-1" }] }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    localStorage.setItem("kairos-refresh", "refresh-token");

    const { getBriefs } = await import("./api");
    await getBriefs();

    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(fetchMock.mock.calls[2][1]).toEqual(expect.objectContaining({
      headers: expect.objectContaining({ Authorization: "Bearer refreshed-token" }),
    }));
  });

  it("shares one refresh between requests that 401 at the same time", async () => {
    let release!: () => void;
    const refreshed = new Promise<Response>((resolve) => {
      release = () => resolve(new Response(JSON.stringify({ access_token: "fresh-token" }), { status: 200 }));
    });
    const fetchMock = vi.fn().mockReturnValue(refreshed);
    vi.stubGlobal("fetch", fetchMock);
    localStorage.setItem("kairos-refresh", "refresh-token");

    const { refreshAccessToken } = await import("./api");
    const all = Promise.all([refreshAccessToken(), refreshAccessToken(), refreshAccessToken()]);
    release();

    await expect(all).resolves.toEqual([true, true, true]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("clears the session when the refreshed GET is also rejected", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(null, { status: 401 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ access_token: "refreshed-token" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(null, { status: 401 }));
    vi.stubGlobal("fetch", fetchMock);
    localStorage.setItem("kairos-refresh", "refresh-token");

    const { getBriefs } = await import("./api");
    // Rejects rather than resolving to a fixture — the session teardown is what matters here.
    await expect(getBriefs()).rejects.toThrow();

    expect(localStorage.getItem("kairos-token")).toBeNull();
    expect(localStorage.getItem("kairos-refresh")).toBeNull();
  });

  it("keeps the session when the sign-in service is unavailable", async () => {
    // A sign-in outage or rate limit used to answer the refresh with 401, and the user was signed out.
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(null, { status: 401 }))
      .mockResolvedValueOnce(new Response(null, { status: 503 }));
    vi.stubGlobal("fetch", fetchMock);
    localStorage.setItem("kairos-token", "stale-token");
    localStorage.setItem("kairos-refresh", "refresh-token");

    const { ackBrief } = await import("./api");
    await expect(ackBrief("brief-1", {})).rejects.toThrow("HTTP 503");

    expect(localStorage.getItem("kairos-refresh")).toBe("refresh-token");
  });

  it("clears the session when the refreshed write is also rejected", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(null, { status: 401 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ access_token: "refreshed-token" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(null, { status: 401 }));
    vi.stubGlobal("fetch", fetchMock);
    localStorage.setItem("kairos-refresh", "refresh-token");

    const { ackBrief } = await import("./api");
    await expect(ackBrief("brief-1", {})).rejects.toThrow("HTTP 401");

    expect(localStorage.getItem("kairos-token")).toBeNull();
    expect(localStorage.getItem("kairos-refresh")).toBeNull();
  });

  it("refreshes before retrying a multipart voice upload", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(null, { status: 401 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ access_token: "refreshed-token" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ task_id: "task-1", status: "queued" }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    localStorage.setItem("kairos-refresh", "refresh-token");

    const { submitVoiceNote } = await import("./api");
    await expect(submitVoiceNote("wo-1", new Blob(["audio"]))).resolves.toMatchObject({ task_id: "task-1" });

    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(fetchMock.mock.calls[2][1]).toEqual(expect.objectContaining({
      headers: expect.objectContaining({ Authorization: "Bearer refreshed-token" }),
    }));
  });
});

describe("big uploads", () => {
  const big = () => new File([new Uint8Array(4 * 1024 * 1024 + 1)], "scan.pdf", { type: "application/pdf" });
  const answer = (body: unknown) => new Response(JSON.stringify(body), { status: 200 });
  const form = (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("document_type", "procedure");
    return fd;
  };

  beforeEach(() => vi.stubEnv("NEXT_PUBLIC_STORAGE_URL", "https://vault.s3.ap-south-1.amazonaws.com"));
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("sends a big file straight to storage, without the session token, then names it to the API", async () => {
    localStorage.setItem("kairos-token", "secret-token");
    const headers = { "Content-Type": "application/octet-stream", "If-None-Match": "*" };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(answer({ upload_id: "U1", url: "https://vault.s3.ap-south-1.amazonaws.com/put?token=t", headers }))
      .mockResolvedValueOnce(new Response("{}", { status: 200 }))
      .mockResolvedValueOnce(answer({ status: "accepted", document_id: "DOC-1" }));
    vi.stubGlobal("fetch", fetchMock);
    const file = big();
    const { ingestDocument } = await import("./api");
    await expect(ingestDocument(form(file))).resolves.toMatchObject({ document_id: "DOC-1" });

    const [link, put, ingest] = fetchMock.mock.calls;
    expect(String(link[0])).toMatch(/\/documents\/upload-link$/);
    expect(JSON.parse(link[1].body)).toEqual({ size: file.size });
    expect(put[0]).toBe("https://vault.s3.ap-south-1.amazonaws.com/put?token=t");
    expect(put[1]).toMatchObject({ method: "PUT", headers, body: file });
    expect(JSON.stringify(put[1].headers)).not.toContain("secret-token");
    expect(Object.fromEntries(ingest[1].body)).toEqual({
      document_type: "procedure", upload_id: "U1", file_name: "scan.pdf", content_type: "application/pdf",
    });
  });

  it("says storage refused the file and files nothing", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(answer({ upload_id: "U1", url: "https://vault.s3.ap-south-1.amazonaws.com/put" }))
      .mockResolvedValueOnce(new Response("{}", { status: 400 }));
    vi.stubGlobal("fetch", fetchMock);
    const { ingestDocument } = await import("./api");
    await expect(ingestDocument(form(big()))).rejects.toThrow("File storage refused the file");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it.each([
    ["a small file", "https://vault.s3.ap-south-1.amazonaws.com", () => new File(["x"], "a.txt")],
    ["any file when no storage address is set", "", big],
  ])("sends %s through the API as before", async (_name, url, file) => {
    vi.stubEnv("NEXT_PUBLIC_STORAGE_URL", url);
    const fetchMock = vi.fn().mockResolvedValue(answer({ status: "accepted", document_id: "DOC-1" }));
    vi.stubGlobal("fetch", fetchMock);
    const { ingestDocument } = await import("./api");
    await ingestDocument(form(file()));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][1].body.get("file")).toBeInstanceOf(File);
  });
});

describe("no fixture fallbacks", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("throws when the audit-pack backend is unavailable, instead of serving a fixture", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
    const { getAuditPack } = await import("./api");

    // Was: returned a fabricated AuditPack tagged source:"demo" with invented clauses and
    // evidence. The live-only guard discarded it anyway, so the only thing it achieved was
    // making a failure look like a compliance record in the source.
    await expect(getAuditPack("OISD-117")).rejects.toThrow();
  });
});

describe("events: empty and offline are honest", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  it("throws when the backend is unavailable", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
    const { getEvents } = await import("./api");

    await expect(getEvents({ limit: 4 })).rejects.toThrow();
  });

  it("returns an empty live list rather than substituting demo events", async () => {
    // This is the important one. getEvents used to swap in fixtures when a *successful*
    // request returned zero items — fabricating data on a 200, not just on failure.
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({
      items: [], total: 0, limit: 50, offset: 0,
    }), { status: 200, headers: { "Content-Type": "application/json" } })));

    const { getEvents } = await import("./api");
    const result = await getEvents();

    expect(result.source).toBe("live");
    expect(result.data.items).toHaveLength(0);
  });
});

describe("empty lists and the stream error frame", () => {
  beforeEach(() => {
    vi.resetModules();
    delete process.env.NEXT_PUBLIC_AUTH_STRICT;
    localStorage.clear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200 });

  it("resolves an empty asset registry and an empty vault instead of throwing", async () => {
    vi.stubGlobal("fetch", vi.fn().mockImplementation(async () => json({ items: [], total: 0, limit: 100, offset: 0 })));

    const { getAssets, getDocuments } = await import("./api");
    await expect(getAssets()).resolves.toMatchObject({ data: { items: [] }, source: "live" });
    await expect(getDocuments()).resolves.toMatchObject({ data: { items: [] }, source: "live" });
  });

  it("still throws when the list envelope has no items at all", async () => {
    vi.stubGlobal("fetch", vi.fn().mockImplementation(async () => json({})));

    const { getAssets } = await import("./api");
    await expect(getAssets()).rejects.toThrow("no items");
  });

  it("rejects the answer when the stream carries an error frame", async () => {
    const sse = 'event: delta\ndata: {"text":"The pump"}\n\nevent: error\ndata: {"message":"Synthesis stream failed."}\n\n';
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response(sse, { status: 200, headers: { "Content-Type": "text/event-stream" } })));

    const { synthesize } = await import("./api");
    await expect(synthesize("why", undefined, undefined, () => {})).rejects.toThrow("Synthesis stream failed.");
  });

  it("refreshes and retries the stream on a 401 instead of signing out", async () => {
    localStorage.setItem("kairos-token", "expired-token");
    localStorage.setItem("kairos-refresh", "refresh-token");
    const sse = 'event: done\ndata: {"answer":"ok","sources":[],"confidence":0.9,"refused":false,"safety_critical":false}\n\n';
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(null, { status: 401 }))
      .mockResolvedValueOnce(json({ access_token: "fresh-token" }))
      .mockResolvedValueOnce(new Response(sse, { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    const { synthesize } = await import("./api");
    await expect(synthesize("why", undefined, undefined, () => {})).resolves.toMatchObject({ answer: "ok" });
    expect(fetchMock.mock.calls[2][1].headers).toMatchObject({ Authorization: "Bearer fresh-token" });
    expect(localStorage.getItem("kairos-token")).toBe("fresh-token");
  });

  it("skips a frame it cannot parse and still finishes on done", async () => {
    const sse = 'event: delta\ndata: {not json\n\nevent: done\ndata: {"answer":"ok","sources":[],"confidence":0.9,"refused":false,"safety_critical":false}\n\n';
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response(sse, { status: 200 })));

    const { synthesize } = await import("./api");
    await expect(synthesize("why", undefined, undefined, () => {})).resolves.toMatchObject({ answer: "ok" });
  });

  // The client ran GET /search first and posted it as `context`, which the
  // server ignores, so every question ran the hybrid search twice.
  it("asks the server once, and keeps its titles, citations and the reason text is withheld", async () => {
    const sse =
      'event: status\ndata: {"stage":"synthesizing","reason":"Safety-critical category"}\n\n' +
      'event: done\ndata: {"answer":"ok","sources":[{"document_id":"D-1","title":"OEM manual","text":"Torque 40 Nm","authority_level":3,"vault_url":"v","status":"superseded","occurred_at":null},{"document_id":"D-2","title":"Field note","text":"x","authority_level":5}],"sources_used":[1],"confidence":0.9,"refused":false,"safety_critical":true}\n\n';
    const fetchMock = vi.fn().mockResolvedValueOnce(new Response(sse, { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const onSources = vi.fn();

    const { synthesize } = await import("./api");
    const answer = await synthesize("torque?", undefined, onSources, () => {});

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String(fetchMock.mock.calls[0][0])).toContain("/search/synthesize/stream");
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ query: "torque?" });
    expect(onSources).toHaveBeenCalledWith(expect.objectContaining({ is_synthesizing: true, status_reason: "Safety-critical category" }));
    expect(answer.sources.map((x) => [x.title, x.excerpt, x.cited])).toEqual([["OEM manual", "Torque 40 Nm", true], ["Field note", "x", false]]);
    expect(answer.sources[0].vault_url).toBe("v");
    expect(answer.sources.map((x) => [x.superseded, x.occurred_at])).toEqual([[true, null], [false, undefined]]);
  });
});

describe("overview adapters", () => {
  beforeEach(() => vi.resetModules());
  afterEach(() => vi.unstubAllGlobals());

  it("keeps the cross-site site names, so the page shows names rather than ids", async () => {
    const body = { patterns: [], sites: ["SITE_DEMO"], site_names: { SITE_DEMO: "Bharuch Complex" }, window_days: 180, min_events: 2 };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status: 200 })));
    const { getCrossSitePatterns } = await import("./api");
    expect((await getCrossSitePatterns()).data.site_names).toEqual({ SITE_DEMO: "Bharuch Complex" });
  });

  it("reads a limit's value from the graph, and a copy saved before limits had one", async () => {
    const edge = { relationship_type: "MAX_OPERATING_PRESSURE", document_id: "D", authority_level: 3, verification_status: "unverified" };
    const facts = [
      { edge: { ...edge, value: "18.5 bar", restated: false, differs: true }, target: { concept_id: "LIMIT-MAX_OPERATING_PRESSURE" } },
      { edge: { ...edge, relationship_type: "DOCUMENTED_BY" }, target: { name: "sop.pdf" } },
    ];
    vi.stubGlobal("fetch", vi.fn(async (url: string) => new Response(JSON.stringify(
      String(url).endsWith("/knowledge") ? { facts } : String(url).endsWith("/aliases") ? [] : { asset_id: "HE-301", name: "E" }), { status: 200 })));
    const { getAssetDetail } = await import("./api");
    const [limit, link] = (await getAssetDetail("HE-301")).data!.knowledge!;
    expect(limit).toMatchObject({ relationshipLabel: "Max operating pressure", limit: { value: "18.5 bar", restated: false, differs: true } });
    expect(link.limit).toBeUndefined();
  });

  it("lists an asset once in a blast radius, unverified if any of its links is", async () => {
    const link = (edge_id: string, verification_status: string) => ({ edge: { edge_id, verification_status }, source: { asset_id: "HE-301", name: "Exchanger" }, target: {} });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ document_id: "D-1", affected_count: 1, affected: [link("a", "verified"), link("b", "unverified")] }), { status: 200 })));
    const { getBlastRadius } = await import("./api");
    expect((await getBlastRadius("D-1")).data!.items).toMatchObject([{ asset_id: "HE-301", flagged_for_review: true }]);
  });

  it("asks for the event summary in the viewer's days", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ total: 0, by_priority: {}, by_type: {}, daily: [] }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const { getEventSummary } = await import("./api");
    await getEventSummary({ priority: "high" });
    const url = new URL(String(fetchMock.mock.calls[0][0]), "http://x");
    expect(url.searchParams.get("tz_offset")).toBe(String(-new Date().getTimezoneOffset()));
    expect(url.searchParams.get("priority")).toBe("high");
  });
});
