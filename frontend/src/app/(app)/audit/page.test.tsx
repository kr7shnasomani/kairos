import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AuditLogEntry } from "@/lib/types";
import AuditPage from "./page";

const mocks = vi.hoisted(() => ({
  getAuditLog: vi.fn(),
  getAuditSummary: vi.fn(),
  exportAuditLog: vi.fn(),
  search: "",
  replace: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  getAuditLog: mocks.getAuditLog,
  getAuditSummary: mocks.getAuditSummary,
  exportAuditLog: mocks.exportAuditLog,
}));
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(mocks.search),
  useRouter: () => ({ replace: mocks.replace }),
  usePathname: () => "/audit",
}));

function entry(i: number, over: Partial<AuditLogEntry> = {}): AuditLogEntry {
  return {
    log_id: `AL-${i}`, entity_type: "document", entity_id: `DOC-${i}`, action: "quarantine_promoted",
    performed_by: "engineer_kiran", timestamp: "2026-07-14T10:00:00.000Z", ...over,
  };
}

function respond(items: AuditLogEntry[], total = items.length, byType: Record<string, number> = { document: total }) {
  mocks.getAuditLog.mockResolvedValue({ data: { items, total }, source: "live" });
  mocks.getAuditSummary.mockResolvedValue({ data: { total, by_entity_type: byType }, source: "live" });
}

describe("AuditPage", () => {
  beforeEach(() => {
    mocks.search = "";
  });
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("pages on the server and counts the whole log, not the loaded page", async () => {
    respond(Array.from({ length: 25 }, (_, i) => entry(i)), 1764, { query: 573, document: 985, asset: 206 });
    mocks.search = "page=3";

    render(<AuditPage />);

    expect(await screen.findByText(/Showing 51–75 of 1,764/)).toBeInTheDocument();
    expect(mocks.getAuditLog).toHaveBeenCalledWith({ entity_id: undefined, entity_type: undefined, limit: 25, offset: 50 });
    await waitFor(() => expect(screen.getByRole("button", { name: /Document/ })).toHaveTextContent("985"));
    expect(screen.getByRole("button", { name: /All/ })).toHaveTextContent("1764");

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(mocks.replace).toHaveBeenCalledWith("/audit?page=4", { scroll: false });
    fireEvent.click(screen.getByRole("button", { name: /Document/ }));
    expect(mocks.replace).toHaveBeenCalledWith("/audit?type=document", { scroll: false });
  });

  it("reads the filter from the URL and asks the server for it", async () => {
    respond([entry(1)]);
    mocks.search = "entity_id=EQ-101&type=document";

    render(<AuditPage />);

    await screen.findByText("DOC-1");
    expect(mocks.getAuditLog).toHaveBeenCalledWith(expect.objectContaining({ entity_id: "EQ-101", entity_type: "document" }));
    expect(mocks.getAuditSummary).toHaveBeenCalledWith("EQ-101");
    expect(screen.getByLabelText("Filter by entity ID")).toHaveValue("EQ-101");
  });

  it("starts a new entity search from All, so a kept type tab cannot empty the table", async () => {
    respond([entry(1)]);
    mocks.search = "type=moc_item";

    render(<AuditPage />);
    fireEvent.change(await screen.findByLabelText("Filter by entity ID"), { target: { value: " EQ-101 " } });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));

    expect(mocks.replace).toHaveBeenCalledWith("/audit?entity_id=EQ-101", { scroll: false });
  });

  it("says a search matched nothing, and that the match is exact", async () => {
    respond([], 0, {});
    mocks.search = "entity_id=eq-101";

    render(<AuditPage />);

    expect(await screen.findByText(/No entries match the entity ID/)).toHaveTextContent("exact and case-sensitive");
    expect(screen.getByRole("button", { name: "Export JSON" })).toBeDisabled();
    expect(screen.getByLabelText("Filter by entity ID")).toBeInTheDocument();
  });

  it("gives the reason on a failed load and keeps the filter", async () => {
    mocks.getAuditLog.mockRejectedValue(new TypeError("Failed to fetch"));
    mocks.getAuditSummary.mockRejectedValue(new TypeError("Failed to fetch"));

    render(<AuditPage />);

    expect(await screen.findByRole("alert")).toHaveTextContent("could not be reached");
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(screen.getByLabelText("Filter by entity ID")).toBeInTheDocument();
  });

  it("labels actions and types in words and shows a whole Copilot query", async () => {
    const query = "What is the maximum operating pressure for HE-301 during start-up?";
    respond([
      entry(1, { action: "rca_pack_generated", entity_type: "moc_item" }),
      entry(2, { action: "synthesis", entity_type: "query", entity_id: "", metadata: { query, refused: false } }),
      entry(3, { action: "ingest_lag_recorded", metadata: { note: "observation only", lag_minutes: 11520.17 } }),
    ], 3, { moc_item: 1, query: 1, document: 1 });

    render(<AuditPage />);

    expect(await screen.findByText("RCA pack generated")).toBeInTheDocument();
    expect(screen.getAllByText("Engineer kiran").length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: /MoC item/ })).toBeInTheDocument();
    expect(screen.getByTitle(`"${query}", answered`)).toBeInTheDocument();
    expect(screen.getByText("ingested 8 days after its source time")).toBeInTheDocument();
  });

  it("exports through the server, which masks personal identifiers", async () => {
    respond([entry(1)]);
    mocks.exportAuditLog.mockResolvedValue({ items: [{ id: 1 }], total: 6000, exported: 5000, truncated: true, pii_counts: {}, note: "" });
    const createObjectURL = vi.fn(() => "blob:x");
    Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() });
    mocks.search = "type=document";

    render(<AuditPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Export JSON" }));

    expect(await screen.findByRole("status")).toHaveTextContent("newest 5,000 of 6,000");
    expect(mocks.exportAuditLog).toHaveBeenCalledWith({ entity_type: "document", entity_id: undefined });
    expect(createObjectURL).toHaveBeenCalled();
  });

  it("shows exact timestamps, not only relative", async () => {
    respond([entry(1)]);

    render(<AuditPage />);

    await waitFor(() => expect(screen.getByText(/2026-07-14 10:00:00/)).toBeInTheDocument());
  });

  it("keeps entity ids out of the alarm colour and drops the row number", async () => {
    respond([entry(1)]);

    render(<AuditPage />);

    const entityId = await screen.findByText("DOC-1");
    expect(entityId).toHaveClass("text-ink");
    expect(entityId).not.toHaveClass("text-danger", "text-accent");
    expect(screen.queryByText("AL-1")).not.toBeInTheDocument();
  });
});
