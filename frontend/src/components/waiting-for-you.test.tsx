import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useWaiting, WaitingForYou } from "./waiting-for-you";

const api = vi.hoisted(() => ({ getWaitingForMe: vi.fn(), answerInfoRequest: vi.fn() }));
vi.mock("@/lib/api", () => api);
const role = vi.hoisted(() => ({ value: "field_worker" }));
vi.mock("./use-role", async (original) => ({
  ...(await original<typeof import("./use-role")>()),
  useMe: () => ({ id: "u-1", role: role.value }),
}));

const waiting = (over = {}) => ({ data: { interviews: [], info_requests: [], ...over }, source: "live" });
const question = { item_id: "i-1", asset_id: "EQ-101", content: "Smell near the pump", submitted_at: "2026-12-01T00:00:00Z", questions: ["Which pump?"] };

/** As the Briefs page uses it. */
const Inbox = () => <WaitingForYou {...useWaiting()} />;

describe("WaitingForYou", () => {
  afterEach(() => { cleanup(); vi.clearAllMocks(); role.value = "field_worker"; });

  it("sends the answer to a reviewer's question and then lets it go", async () => {
    api.getWaitingForMe.mockResolvedValueOnce(waiting({ info_requests: [question] })).mockResolvedValue(waiting());
    api.answerInfoRequest.mockResolvedValue({ status: "answered" });
    render(<Inbox />);

    fireEvent.change(await screen.findByLabelText("Which pump?"), { target: { value: "The standby one " } });
    fireEvent.click(screen.getByRole("button", { name: "Send answer" }));
    await waitFor(() => expect(api.answerInfoRequest).toHaveBeenCalledWith("i-1", "The standby one"));
    await waitFor(() => expect(screen.queryByText("Which pump?")).not.toBeInTheDocument());
  });

  it("keeps the answer on screen when it could not be sent", async () => {
    api.getWaitingForMe.mockResolvedValue(waiting({ info_requests: [question] }));
    api.answerInfoRequest.mockRejectedValue(new Error("offline"));
    render(<Inbox />);

    fireEvent.change(await screen.findByLabelText("Which pump?"), { target: { value: "The standby one" } });
    fireEvent.click(screen.getByRole("button", { name: "Send answer" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not send your answer.");
    expect(screen.getByLabelText("Which pump?")).toHaveValue("The standby one");
  });

  it("links to an interview that is waiting", async () => {
    api.getWaitingForMe.mockResolvedValue(waiting({ interviews: [{ work_order_id: "WO 7", asset_id: null, created_at: "", question_count: 3 }] }));
    render(<Inbox />);
    expect(await screen.findByRole("link", { name: "Answer the questions" })).toHaveAttribute("href", "/field/elicitation/WO%207");
  });

  it("asks nothing for a role that cannot open the field pages", () => {
    role.value = "compliance";
    render(<Inbox />);
    expect(api.getWaitingForMe).not.toHaveBeenCalled();
  });
});
