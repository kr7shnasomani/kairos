import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { settleRecheck } from "@/lib/api";
import type { QuarantineItem } from "@/lib/types";
import { ActionModals } from "./actions";

vi.mock("@/lib/api", () => ({
  promoteQuarantine: vi.fn(),
  disputeQuarantine: vi.fn(),
  requestQuarantineInfo: vi.fn(),
  resolveDeviationFlag: vi.fn(),
  settleRecheck: vi.fn().mockResolvedValue({}),
}));

let demo = false;
vi.mock("@/components/use-role", () => ({ useIsDemo: () => demo }));

const flag = { item_id: "q-1", asset_id: "EQ-101", input_type: "deviation_flag", review_status: "pending" } as QuarantineItem;

describe("promote", () => {
  afterEach(() => { demo = false; cleanup(); });
  const offered = () => {
    render(<ActionModals item={flag} mode="promote" busy={false} onClose={vi.fn()} run={vi.fn()} />);
    return within(screen.getByLabelText("Authority level")).getAllByRole("option").map((o) => o.textContent);
  };

  it("offers every authority level to a role that may assert it", () => {
    expect(offered()).toEqual(["L1", "L2", "L3", "L4", "L5"]);
  });

  it("offers the demo account only the levels the API will keep", () => {
    demo = true;
    expect(offered()).toEqual(["L4", "L5"]);
  });

  it("asks for a kind of link, except for a limit, which is promoted as that limit", () => {
    offered();
    expect(screen.getByLabelText("Relationship type")).toBeInTheDocument();
    cleanup();
    render(<ActionModals item={{ ...flag, session_context: { limit: { parameter: "SET_PRESSURE", value: "18 barg" } } }} mode="promote" busy={false} onClose={vi.fn()} run={vi.fn()} />);
    expect(screen.queryByLabelText("Relationship type")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Confirm promote" })).toBeEnabled();
  });
});

describe("resolve deviation", () => {
  afterEach(cleanup);

  it("offers only dismissal to a role that cannot promote", () => {
    // Confirming a deviation marks its quarantine item promoted, which the API allows reliability and admin only.
    render(<ActionModals item={flag} mode="resolve-deviation" busy={false} canConfirmDeviation={false} onClose={vi.fn()} run={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Confirm deviation" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Not a deviation" })).toBeInTheDocument();
    expect(screen.getByText(/needs reliability or admin/)).toBeInTheDocument();
  });

  it("offers confirmation to a role that can promote", () => {
    render(<ActionModals item={flag} mode="resolve-deviation" busy={false} canConfirmDeviation onClose={vi.fn()} run={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Confirm deviation" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Not a deviation" })).toBeInTheDocument();
  });
});

describe("settle recheck", () => {
  afterEach(cleanup);
  const reported = {
    ...flag,
    input_type: "field_observation",
    session_context: { rev: 2, kind: "brief_recheck", brief_id: "B-1", headline: "P-101", reports: [], sources: [{ document_id: "DOC-A", title: "Seal bulletin" }, { document_id: "DOC-B", title: "Manual" }] },
  } as unknown as QuarantineItem;
  const run = vi.fn((mutate: () => Promise<unknown>) => void mutate());

  it("marks only the documents the reviewer ticked", () => {
    render(<ActionModals item={reported} mode="settle-recheck" busy={false} onClose={vi.fn()} run={run} />);
    expect(screen.getByRole("button", { name: "Mark facts as disputed" })).toBeDisabled();
    fireEvent.click(screen.getByLabelText("Seal bulletin"));
    fireEvent.click(screen.getByRole("button", { name: "Mark facts as disputed" }));
    expect(settleRecheck).toHaveBeenLastCalledWith("q-1", ["DOC-A"], undefined, 2);
  });

  it("can say the brief was right", () => {
    render(<ActionModals item={reported} mode="settle-recheck" busy={false} onClose={vi.fn()} run={run} />);
    fireEvent.click(screen.getByRole("button", { name: "The brief was right" }));
    expect(settleRecheck).toHaveBeenLastCalledWith("q-1", [], undefined, 2);
  });
});
