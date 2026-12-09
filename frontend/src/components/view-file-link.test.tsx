import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ViewFileLink } from "./view-file-link";

const mocks = vi.hoisted(() => ({ getArtifactUrl: vi.fn(), role: "engineer" as string | null }));
vi.mock("@/lib/api", () => ({ getArtifactUrl: mocks.getArtifactUrl }));
vi.mock("./use-role", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./use-role")>()),
  useRole: () => mocks.role,
}));

describe("ViewFileLink", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  // Red team 2026-11-30: brief evidence linked the authenticated vault URL (always a 400), and a
  // window.open after an await is blocked as a popup on Safari and iOS.
  it("opens the tab inside the click, then points it at a signed URL", async () => {
    const tab = { opener: {}, location: { href: "" }, close: vi.fn() };
    const open = vi.fn().mockReturnValue(tab);
    vi.stubGlobal("open", open);
    mocks.getArtifactUrl.mockResolvedValue("https://signed.example/doc?token=t");

    render(<ViewFileLink documentId="DOC-1" label="Download" download accessibleName="Download pump.pdf" />);
    fireEvent.click(screen.getByRole("button", { name: "Download pump.pdf" }));

    expect(open).toHaveBeenCalledWith("about:blank", "_blank");
    await waitFor(() => expect(tab.location.href).toBe("https://signed.example/doc?token=t"));
    expect(tab.opener).toBeNull();
    // Download always downloads; an Open asks for inline rendering of safe types.
    expect(mocks.getArtifactUrl).toHaveBeenCalledWith("DOC-1", false);
  });

  it("closes the blank tab and offers a retry when no signed URL comes back", async () => {
    const tab = { opener: {}, location: { href: "" }, close: vi.fn() };
    vi.stubGlobal("open", vi.fn().mockReturnValue(tab));
    mocks.getArtifactUrl.mockResolvedValue(null);

    render(<ViewFileLink documentId="DOC-1" />);
    fireEvent.click(screen.getByRole("button"));

    expect(await screen.findByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(tab.close).toHaveBeenCalled();
  });

  // Review 2026-12-09: a field worker saw "View file" on brief evidence, and the API refuses it
  // the signed URL, so a click could only ever end in "Retry".
  it("is not offered to a role that cannot open documents", () => {
    mocks.role = "field_worker";
    render(<ViewFileLink documentId="DOC-1" />);
    expect(screen.queryByRole("button")).toBeNull();
    mocks.role = "engineer";
  });
});
