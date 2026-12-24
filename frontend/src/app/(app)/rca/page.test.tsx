import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { rcaFor } from "@/lib/rca";
import type { RcaPack } from "@/lib/types";
import RcaPage from "./page";

const mocks = vi.hoisted(() => ({ getRcaPack: vi.fn(), params: new URLSearchParams() }));

vi.mock("@/lib/api", async (orig) => ({ errorStatus: (await orig<typeof import("@/lib/api")>()).errorStatus, getRcaPack: mocks.getRcaPack }));
vi.mock("next/navigation", () => ({ useSearchParams: () => mocks.params }));
vi.mock("@/components/view-file-link", () => ({
  ViewFileLink: ({ documentId, accessibleName }: { documentId: string; accessibleName?: string }) => <button aria-label={accessibleName}>{`open ${documentId}`}</button>,
}));

// jsdom has no ResizeObserver; recharts' ResponsiveContainer needs one.
vi.stubGlobal("ResizeObserver", class {
  observe() {}
  unobserve() {}
  disconnect() {}
});

async function assemble() {
  fireEvent.click(screen.getByRole("button", { name: "Assemble RCA pack" }));
  await waitFor(() => expect(mocks.getRcaPack).toHaveBeenCalled());
}

describe("RcaPage", () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("uses a responsive analysis workspace and structured result panels", async () => {
    mocks.getRcaPack.mockResolvedValue(rcaFor("EQ-101", "SEAL-FAIL"));

    render(<RcaPage />);

    expect(screen.getByTestId("rca-workspace")).toHaveClass("max-w-[1400px]");
    expect(screen.getByTestId("rca-builder")).toHaveClass("rounded-xl", "bg-surface");
    expect(screen.getByTestId("rca-builder-fields")).toHaveClass("lg:grid-cols-[minmax(140px,0.7fr)_minmax(180px,1fr)_180px_auto]");

    await assemble();
    // Page default asset is EQ-101 (canonical golden asset).
    expect(mocks.getRcaPack).toHaveBeenCalledWith(
      "EQ-101",
      "SEAL-FAIL",
      expect.stringMatching(/T00:00:00Z$/),
      false,
    );
    expect(await screen.findByTestId("rca-result-grid")).toHaveClass("lg:grid-cols-[3fr_2fr]");
    expect(screen.getByRole("heading", { name: "Timeline" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Ranked hypotheses" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Supporting documents" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Export JSON" })).toHaveAttribute("download", "EQ-101-SEAL-FAIL-rca.json");
  });

  it("renders dashes, not crashes, for missing confidence and evidence weights", async () => {
    const base = rcaFor("P-101", "SEAL-FAIL");
    const pack = {
      ...base,
      confidence: undefined,
      hypotheses: [{ hypothesis: "Seal wear", evidence_weight: undefined, sources: [] }],
      supporting_documents: [{ ...base.supporting_documents[0], match: undefined }],
    } as unknown as RcaPack;
    mocks.getRcaPack.mockResolvedValue(pack);

    render(<RcaPage />);
    await assemble();

    expect(await screen.findByText("not reported")).toBeInTheDocument();
    expect(screen.getByText("Confidence")).toBeInTheDocument();
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText(/NaN/)).not.toBeInTheDocument();
  });

  it("names an event's source in plain words, never the backend table name", async () => {
    mocks.getRcaPack.mockResolvedValue(rcaFor("P-101", "SEAL-FAIL"));
    render(<RcaPage />);
    await assemble();
    expect((await screen.findAllByText("plant events")).length).toBeGreaterThan(0);
    expect(screen.queryByText("operational_events")).not.toBeInTheDocument();
  });

  it("shows the investigation steps, each hypothesis's check, and what was dropped", async () => {
    const base = rcaFor("P-101", "SEAL-FAIL");
    mocks.getRcaPack.mockResolvedValue({
      ...base,
      investigation: [{ tool: "sister_assets", args: {}, why: "Same failure on sister pumps?", found: "2 SEAL-FAIL work orders on 1 of 3 sister assets" }],
      hypotheses: [{ ...base.hypotheses[0], check: "supported", check_reason: "Stated in the bulletin." }],
      dropped_hypotheses: [{ hypothesis: "Operator error", evidence_weight: 0.2, sources: [], check: "dropped", check_reason: "Cites no source document." }],
    } satisfies RcaPack);
    render(<RcaPage />);
    await assemble();

    expect(await screen.findByRole("heading", { name: "Investigation" })).toBeInTheDocument();
    expect(screen.getByText("Sister equipment")).toBeInTheDocument();
    expect(screen.getByText("2 SEAL-FAIL work orders on 1 of 3 sister assets")).toBeInTheDocument();
    expect(screen.getByText("Checked against its sources")).toBeInTheDocument();
    expect(screen.getByText("Dropped after checking (1)")).toBeInTheDocument();
    expect(screen.getByText("Cites no source document.")).toBeInTheDocument();
  });

  it("shows no investigation card for a pack without steps", async () => {
    mocks.getRcaPack.mockResolvedValue(rcaFor("P-101", "SEAL-FAIL"));
    render(<RcaPage />);
    await assemble();
    await screen.findByRole("heading", { name: "Timeline" });
    expect(screen.queryByRole("heading", { name: "Investigation" })).not.toBeInTheDocument();
  });

  it("withholds hypotheses on refusal but keeps the facts: timeline and documents", async () => {
    mocks.getRcaPack.mockResolvedValue(rcaFor("P-101", "PSV-RELIEF"));

    render(<RcaPage />);
    await assemble();

    expect(await screen.findByText(/no hypotheses are shown/i)).toBeInTheDocument();
    expect(screen.queryByTestId("rca-result-grid")).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Ranked hypotheses" })).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Timeline" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Supporting documents" })).toBeInTheDocument();
    // The model's own availability and confidence are not shown beside a refusal.
    expect(screen.getByText("Hypotheses withheld")).toBeInTheDocument();
    expect(screen.queryByText("Synthesis available")).not.toBeInTheDocument();
  });

  // Timeline only: the facts take the full width instead of sitting beside an empty box that
  // repeated the banner a third time.
  it("shows the timeline-only notice once, with no empty hypotheses card", async () => {
    const pack = { ...rcaFor("P-101", "SEAL-FAIL"), synthesis_available: false, hypotheses: [] };
    mocks.getRcaPack.mockResolvedValue(pack);

    render(<RcaPage />);
    await assemble();

    expect(await screen.findByText(/The model did not return an analysis/)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Ranked hypotheses" })).not.toBeInTheDocument();
    expect(screen.getByTestId("rca-result-grid")).not.toHaveClass("lg:grid-cols-[3fr_2fr]");
  });

  it("puts the hypotheses first on a phone and says plainly when there are none", async () => {
    mocks.getRcaPack.mockResolvedValue({ ...rcaFor("P-101", "SEAL-FAIL"), hypotheses: [] });
    render(<RcaPage />);
    await assemble();

    const panel = (await screen.findByRole("heading", { name: "Ranked hypotheses" })).closest("div.order-first");
    expect(panel).toHaveClass("lg:order-none");
    expect(screen.getByText("No hypotheses were generated from this evidence.")).toBeInTheDocument();
  });

  it("shows an error card with retry when assembly fails", async () => {
    mocks.getRcaPack.mockRejectedValueOnce(new Error("boom")).mockResolvedValueOnce(rcaFor("P-101", "SEAL-FAIL"));

    render(<RcaPage />);
    await assemble();

    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByTestId("rca-result-grid")).toBeInTheDocument();
  });

  // Each run is a paid multi-call investigation: repeated clicks used to fire repeated runs.
  it("runs one pack at a time: submit and examples are disabled while it assembles", async () => {
    let resolve: (p: RcaPack) => void = () => {};
    mocks.getRcaPack.mockImplementationOnce(() => new Promise<RcaPack>((r) => { resolve = r; }));

    render(<RcaPage />);
    fireEvent.click(screen.getByRole("button", { name: /mechanical seal failure/ }));
    expect(screen.getByRole("button", { name: "Assemble RCA pack" })).toBeDisabled();
    expect(screen.getByRole("button", { name: /tube fouling/ })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: /tube fouling/ }));
    fireEvent.submit(screen.getByTestId("rca-builder"));
    expect(mocks.getRcaPack).toHaveBeenCalledTimes(1);

    await act(async () => resolve(rcaFor("EQ-101", "SEAL-FAIL")));
    expect(screen.getByRole("button", { name: "Assemble RCA pack" })).toBeEnabled();
  });

  it("says what failed, and offers Retry only when retrying can help", async () => {
    mocks.getRcaPack.mockRejectedValueOnce(new Error("Asset not found (HTTP 404)"));
    render(<RcaPage />);
    await assemble();
    expect(await screen.findByRole("alert")).toHaveTextContent("Asset not found (HTTP 404)");
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
    cleanup();

    mocks.getRcaPack.mockRejectedValueOnce(Object.assign(new Error("signal timed out"), { name: "TimeoutError" }));
    render(<RcaPage />);
    await assemble();
    expect(await screen.findByRole("alert")).toHaveTextContent(/No pack within 90 seconds/);
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("prefills the form from a deep link", () => {
    mocks.params = new URLSearchParams("asset_id=HE-301&failure_code=TUBE-FOUL");
    render(<RcaPage />);
    expect(screen.getByRole("textbox", { name: "Asset" })).toHaveValue("HE-301");
    expect(screen.getByRole("textbox", { name: "Failure code" })).toHaveValue("TUBE-FOUL");
    mocks.params = new URLSearchParams();
  });

  it("does not run with an empty asset or failure code", () => {
    render(<RcaPage />);
    expect(screen.getByRole("textbox", { name: "Asset" })).toBeRequired();
    expect(screen.getByRole("textbox", { name: "Failure code" })).toBeRequired();
  });

  it("badges each cited source's authority, ranks documents by authority, and opens them by signed URL", async () => {
    const base = rcaFor("P-101", "SEAL-FAIL");
    mocks.getRcaPack.mockResolvedValue({
      ...base,
      supporting_documents: [
        { document_id: "DOC-L5", title: "Field note", authority_level: 5, match: 0.9, is_quarantine: true },
        { document_id: "DOC-L1", title: "OISD-117", authority_level: 1, match: null },
      ],
      hypotheses: [{ hypothesis: "Relief set low", evidence_weight: 0.8, sources: ["DOC-L1"] }],
    } satisfies RcaPack);
    render(<RcaPage />);
    await assemble();

    const panel = (await screen.findByRole("heading", { name: "Ranked hypotheses" })).closest("div.overflow-hidden") as HTMLElement;
    // The cited source carries its AuthorityBadge inside the hypotheses panel itself.
    expect(within(panel).getByText("DOC-L1")).toBeInTheDocument();
    expect(within(panel).getByText(/^L1 /)).toBeInTheDocument();
    const opens = screen.getAllByRole("button", { name: /^Open / });
    expect(opens.map((b) => b.getAttribute("aria-label"))).toEqual(["Open OISD-117", "Open Field note"]);
    expect(screen.getByText("Unverified")).toBeInTheDocument();
    expect(screen.getByText("1 hypothesis", { exact: false })).toBeInTheDocument();
  });

  it("does not crash on an event with no type or time, and shows times in UTC", async () => {
    const base = rcaFor("P-101", "SEAL-FAIL");
    mocks.getRcaPack.mockResolvedValue({
      ...base,
      timeline: [
        { event_type: null as unknown as string, occurred_at: "", description: "untyped", source: "neo4j" },
        { event_type: "alarm", occurred_at: "2021-06-18T06:12:00Z", description: "old", source: "neo4j" },
      ],
    } satisfies RcaPack);
    render(<RcaPage />);
    await assemble();

    expect(await screen.findByText("Time unknown")).toBeInTheDocument();
    expect(screen.getByText("Event")).toBeInTheDocument();
    expect(screen.getByText("18 Jun 2021, 06:12 UTC")).toBeInTheDocument();
  });

  const sensors = (over: object) => ({
    status: "read", tags_not_read: 0, source_documents: ["DOC-PID"], unverified_topology_present: false,
    before: { from: "2026-11-13T00:00:00Z", to: "2026-11-20T00:00:00Z" },
    normal: { from: "2026-10-21T00:00:00Z", to: "2026-11-05T00:00:00Z" },
    tags: [{
      tag: "VT-1", shift: "above", unanswered: [],
      before: { count: 50, mean: 6.02, min: 5.9, max: 6.1, first: "2026-11-19T20:00:00Z", last: "2026-11-19T23:50:00Z" },
      normal: { count: 50, mean: 2.02, min: 1.9, max: 2.1, first: "2026-10-21T00:00:00Z", last: "2026-10-21T04:00:00Z" },
    }],
    ...over,
  }) as RcaPack["operating_conditions"];

  it("shows what the sensors read before the failure against a normal period, with the times and the drawing", async () => {
    mocks.getRcaPack.mockResolvedValue({ ...rcaFor("P-101", "SEAL-FAIL"), operating_conditions: sensors({}) });
    render(<RcaPage />);
    await assemble();
    expect(await screen.findByRole("heading", { name: "Operating conditions" })).toBeInTheDocument();
    for (const said of ["VT-1", "Average 6.02", "Average 2.02", "Above its normal range", "DOC-PID"]) expect(screen.getByText(said)).toBeInTheDocument();
    expect(screen.getByText(/50 readings, 19 Nov, 20:00 UTC to 19 Nov, 23:50 UTC/)).toBeInTheDocument();
    expect(screen.queryByText("Simulated")).not.toBeInTheDocument();
  });

  it("labels made-up readings as simulated and draws no conclusion from them", async () => {
    mocks.getRcaPack.mockResolvedValue({ ...rcaFor("P-101", "PSV-RELIEF"), operating_conditions: sensors({ status: "simulated", tags: [{ ...sensors({})!.tags[0], shift: null }] }) });
    render(<RcaPage />);
    await assemble();
    expect(await screen.findByText("Simulated")).toBeInTheDocument();
    expect(screen.getByText(/were not used in the analysis/)).toBeInTheDocument();
    expect(screen.queryByText("Above its normal range")).not.toBeInTheDocument();
  });

  it("tells a sensor the historian did not answer for from one with no readings", async () => {
    const tag = { tag: "VT-1", shift: null, before: null, normal: null, unanswered: ["normal" as const] };
    mocks.getRcaPack.mockResolvedValue({ ...rcaFor("P-101", "SEAL-FAIL"), operating_conditions: sensors({ tags: [tag] }) });
    render(<RcaPage />);
    await assemble();
    expect(await screen.findByText("No readings")).toBeInTheDocument();
    expect(screen.getByText("The historian did not answer")).toBeInTheDocument();
  });

  it.each([
    [{ status: "no_coverage" }, /No verified drawing shows a sensor/],
    [{ status: "no_coverage", unverified_topology_present: true }, /no engineer has verified them yet/],
    [{ status: "unavailable" }, /did not answer in time/],
  ])("says why there are no readings: %o", async (over, reason) => {
    mocks.getRcaPack.mockResolvedValue({ ...rcaFor("P-101", "SEAL-FAIL"), operating_conditions: sensors({ ...over, tags: [] }) });
    render(<RcaPage />);
    await assemble();
    expect(await screen.findByText(reason)).toBeInTheDocument();
  });

  it("still warns after the change was rejected, without claiming a sign-off is awaited", async () => {
    mocks.getRcaPack.mockResolvedValue({
      ...rcaFor("P-101", "SEAL-FAIL"),
      pending_moc: [{ conflict_id: "C-1", asset_id: "P-101", parameter: "relief_setpoint", severity: "major", moc_id: "MOC-7", moc_status: "rejected" }],
    } satisfies RcaPack);
    render(<RcaPage />);
    await assemble();
    const banner = await screen.findByTestId("pending-moc-banner");
    expect(banner).toHaveTextContent("Sources disagree on a parameter on this asset. The proposed change was rejected");
    expect(banner).not.toHaveTextContent("sign-off");
  });

  it("discloses a pending MoC on the asset", async () => {
    mocks.getRcaPack.mockResolvedValue({
      ...rcaFor("P-101", "SEAL-FAIL"),
      pending_moc: [{ conflict_id: "C-1", asset_id: "P-101", parameter: "relief_setpoint", severity: "major", moc_id: "MOC-7", moc_status: "pending_approval" }],
    } satisfies RcaPack);
    render(<RcaPage />);
    await assemble();
    expect(await screen.findByTestId("pending-moc-banner")).toHaveTextContent("MOC-7");
  });
});
