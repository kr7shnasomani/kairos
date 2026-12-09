import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { ApiError, postDeviationFlag } from "@/lib/api";
import { afterEach, describe, expect, it, vi } from "vitest";
import DeviationPage from "./page";

vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  getToken: () => null,
  postDeviationFlag: vi.fn(),
}));

function fill() {
  fireEvent.change(screen.getByLabelText(/Asset or tag number/), { target: { value: "P-1101A" } });
  fireEvent.change(screen.getByLabelText(/What you observed/), { target: { value: "Bypass valve open" } });
  fireEvent.click(screen.getByRole("button", { name: "Raise deviation flag" }));
}

describe("DeviationPage", () => {
  afterEach(cleanup);

  it("shows the observation form beside its operational consequence", () => {
    render(<DeviationPage />);

    expect(screen.getByTestId("deviation-workspace")).toHaveClass("max-w-[1400px]");
    expect(screen.getByTestId("deviation-layout")).toHaveClass("xl:grid-cols-[minmax(0,1fr)_300px]");
    expect(screen.getByTestId("deviation-form")).toHaveTextContent("What you observed");
    expect(screen.getByTestId("deviation-context")).toHaveTextContent("What happens next");
    expect(screen.getByLabelText(/Asset or tag number/)).toHaveClass("min-h-[52px]");
    expect(screen.getByLabelText(/What you observed/)).toHaveAttribute("maxLength", "4000");
  });

  it("reports what the server did: the canonical asset, the briefs held and the reference", async () => {
    vi.mocked(postDeviationFlag).mockResolvedValueOnce({ status: "accepted", item_id: "Q-9", asset_id: "DEMO-P-1101A", briefs_frozen: 2, stream_entry_id: null });
    render(<DeviationPage />);
    fill();
    expect(await screen.findByRole("heading", { name: "Deviation flag raised on DEMO-P-1101A" })).toBeInTheDocument();
    expect(screen.getByText(/2 unread briefs for DEMO-P-1101A are now held, and any new brief/)).toBeInTheDocument();
    expect(screen.getByText("Q-9")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Flag another" }));
    expect(screen.getByLabelText(/Asset or tag number/)).toHaveValue("");
  });

  it("shows the server's reason when it refuses the flag", async () => {
    vi.mocked(postDeviationFlag).mockRejectedValueOnce(new ApiError(404, "Asset 'P-1101A' is not registered (HTTP 404)"));
    render(<DeviationPage />);
    fill();
    expect(await screen.findByRole("alert")).toHaveTextContent("is not registered");
    expect(screen.getByRole("alert")).not.toHaveTextContent(/connection/);
  });
});
