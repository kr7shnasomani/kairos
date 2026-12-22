import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getAllDocuments, getAllEvents } from "@/lib/api";
import ProjectsPage from "./page";
import { ClassSection } from "./_components/class-section";

const nav = vi.hoisted(() => ({ search: "", replace: vi.fn() }));
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(nav.search),
  useRouter: () => ({ replace: nav.replace }),
  usePathname: () => "/projects",
}));

const events = [
  { event_id: "EV-1", event_type: "recurring_failure_detected", asset_id: "P-101", occurred_at: "2026-07-15T08:00:00Z", priority: "high", payload: { failure_code: "SEAL-FAIL" }, acknowledged: false },
  { event_id: "EV-2", event_type: "work_order_created", asset_id: "V-247", occurred_at: "2026-07-14T08:00:00Z", priority: "normal", payload: {}, acknowledged: true },
  { event_id: "EV-3", event_type: "work_order_created", asset_id: null, occurred_at: "2026-07-13T08:00:00Z", priority: "normal", payload: {}, acknowledged: true },
];

vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  getToken: () => null,
  getAssets: vi.fn().mockResolvedValue({ data: { items: [
    { asset_id: "P-101", name: "Process pump", equipment_class: "centrifugal_pump", criticality: "critical" },
    { asset_id: "P-102", name: "Standby pump", equipment_class: "centrifugal_pump", criticality: "critical" },
    { asset_id: "V-247", name: "Isolation valve", equipment_class: "control_valve", criticality: "non_critical" },
    { asset_id: "UNIT-1", name: "Crude unit", equipment_class: "process_unit", criticality: "critical" },
  ], total: 4 }, source: "live" }),
  getAllDocuments: vi.fn(),
  getAllEvents: vi.fn(),
}));

const documents = [
  { document_id: "DOC-PUMP-R2", file_name: "seal_series_MS44_service_bulletin_r3.pdf", document_type: "oem_manual", authority_level: 3, source_system: "OEM_portal", status: "active", ingested_at: "2026-07-14T10:00:00Z", ingested_by: "engineer", asset_links: ["P-101"] },
  { document_id: "DOC-PUMP-R1", file_name: "pump-r1.pdf", document_type: "oem_manual", authority_level: 3, source_system: "OEM", status: "superseded", ingested_at: "2025-07-14T10:00:00Z", ingested_by: "engineer", asset_links: ["P-101"], version_chain: "DOC-PUMP-R2" },
  { document_id: "DOC-VALVE", file_name: "valve.pdf", document_type: "procedure", authority_level: 4, source_system: "manual_upload", status: "active", ingested_at: "2026-07-13T10:00:00Z", ingested_by: "engineer", asset_links: ["V-247"] },
];

describe("ProjectsPage", () => {
  beforeEach(() => {
    nav.search = "";
    nav.replace.mockReset();
    Element.prototype.scrollIntoView = vi.fn(); // jsdom has none
    vi.mocked(getAllDocuments).mockResolvedValue({ data: { items: documents, total: 3, limit: 3, offset: 0 }, source: "live" } as never);
    vi.mocked(getAllEvents).mockImplementation(async (type: string) => {
      const items = events.filter((e) => e.event_type === type);
      return { data: { items, total: items.length, limit: 200, offset: 0 }, source: "live" } as never;
    });
  });
  afterEach(cleanup);

  it("counts every equipment class, asset, document and signal, and nothing that is not one", async () => {
    render(<ProjectsPage />);

    const pulse = await screen.findByTestId("projects-portfolio-pulse");
    expect(pulse).toHaveTextContent(/2\s*equipment classes/); // the process unit is not equipment
    expect(pulse).toHaveTextContent(/3\s*equipment assets/);
    expect(pulse).toHaveTextContent(/3\s*documents/);
    expect(pulse).toHaveTextContent(/3\s*maintenance signals/);
    expect(getAllEvents).toHaveBeenCalledWith("work_order_created");
    expect(getAllEvents).not.toHaveBeenCalledWith("alarm_acknowledged");
    // The asset-less work order belongs to no class and no longer makes an empty "Unclassified".
    expect(screen.queryByText("Not linked to equipment")).not.toBeInTheDocument();
    expect(screen.getByTestId("projects-portfolio")).toHaveClass("lg:grid-cols-[220px_minmax(0,1fr)]");

    const pump = screen.getByTestId("project-class-centrifugal-pump");
    expect(screen.getByRole("heading", { level: 2, name: "Centrifugal Pump" })).toBeInTheDocument();
    expect(pump).toHaveTextContent("1 revision");
    expect(screen.getByRole("link", { name: "P-101" })).toHaveAttribute("href", "/assets/P-101");
    expect(screen.getByRole("link", { name: /DOC-PUMP-R2/ })).toHaveAttribute("href", "/documents/DOC-PUMP-R2");
    expect(screen.getByRole("button", { name: /All classes/ })).toHaveTextContent("3 assets");
    expect(screen.getByRole("button", { name: /Control Valve/ })).toHaveTextContent(/1 asset$/); // not "1 assets"
  });

  it("keeps the chosen class in the URL and reads it back", async () => {
    render(<ProjectsPage />);
    fireEvent.click(await screen.findByRole("button", { name: /Control Valve/ }));
    expect(nav.replace).toHaveBeenCalledWith("/projects?class=control_valve", { scroll: false });
    await waitFor(() => expect(Element.prototype.scrollIntoView).toHaveBeenCalled());
    cleanup();

    nav.search = "class=control_valve";
    render(<ProjectsPage />);
    expect(await screen.findByTestId("project-class-control-valve")).toBeInTheDocument();
    expect(screen.queryByTestId("project-class-centrifugal-pump")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Control Valve/ })).toHaveAttribute("aria-pressed", "true");
  });

  it("shows a skeleton while loading, not an empty registry", () => {
    vi.mocked(getAllDocuments).mockReturnValue(new Promise(() => {}));
    render(<ProjectsPage />);
    expect(screen.queryByText(/No registry data/)).not.toBeInTheDocument();
    expect(screen.getByLabelText("Loading")).toBeInTheDocument();
  });

  it("keeps the heading on a failed load and gives the reason", async () => {
    vi.mocked(getAllDocuments).mockRejectedValue(new TypeError("Failed to fetch"));
    render(<ProjectsPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("could not be reached");
    expect(screen.getByRole("heading", { level: 1, name: "Engineering Portfolio" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("shows the whole filename and keeps evidence ids in the link colour", async () => {
    render(<ProjectsPage />);
    expect(await screen.findByTitle("seal_series_MS44_service_bulletin_r3.pdf")).toBeInTheDocument();
    expect(screen.getAllByTestId("evidence-id")[0]).toHaveClass("text-link");
  });

  it("caps a long asset list and opens it on request", () => {
    const assets = Array.from({ length: 13 }, (_, i) => ({ asset_id: `P-${100 + i}`, name: "Pump", equipment_class: "centrifugal_pump", criticality: "critical" }));
    render(<ClassSection group={{ equipment_class: "centrifugal_pump", assets, documents: [], events: [] } as never} title="Centrifugal Pump" id="centrifugal-pump" />);
    const list = screen.getByRole("list", { name: "Centrifugal Pump assets" });
    expect(list.querySelectorAll("li")).toHaveLength(12);
    fireEvent.click(screen.getByRole("button", { name: "Show all 13" }));
    expect(list.querySelectorAll("li")).toHaveLength(13);
    expect(screen.getByRole("button", { name: "Show the first 12 only" })).toHaveAttribute("aria-expanded", "true");
  });
});
