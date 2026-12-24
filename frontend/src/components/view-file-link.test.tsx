import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ViewFileLink } from "./view-file-link";

const mocks = vi.hoisted(() => ({ getArtifactLink: vi.fn(), role: "engineer" as string | null }));
vi.mock("@/lib/api", () => ({ getArtifactLink: mocks.getArtifactLink }));
vi.mock("./use-role", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./use-role")>()),
  useRole: () => mocks.role,
}));

describe("ViewFileLink", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("links an approved field note to its page: it has no stored file to open", () => {
    render(<ViewFileLink documentId="PROMOTED-1" />);
    expect(screen.getByRole("link", { name: "Read note" })).toHaveAttribute("href", "/documents/PROMOTED-1");
  });

  // Brief evidence linked the authenticated vault URL (always a 400), and a
  // window.open after an await is blocked as a popup on Safari and iOS.
  it("opens the tab inside the click, then points it at a signed URL", async () => {
    const tab = { opener: {}, location: { href: "" }, close: vi.fn() };
    const open = vi.fn().mockReturnValue(tab);
    vi.stubGlobal("open", open);
    mocks.getArtifactLink.mockResolvedValue({ url: "https://signed.example/doc?token=t", name: "pump.pdf", shownAs: null });

    render(<ViewFileLink documentId="DOC-1" label="Download" download accessibleName="Download pump.pdf" />);
    fireEvent.click(screen.getByRole("button", { name: "Download pump.pdf" }));

    expect(open).toHaveBeenCalledWith("about:blank", "_blank");
    await waitFor(() => expect(tab.location.href).toBe("https://signed.example/doc?token=t"));
    expect(tab.opener).toBeNull();
    expect(mocks.getArtifactLink).toHaveBeenCalledWith("DOC-1");
  });

  it("closes the blank tab and offers a retry when no signed URL comes back", async () => {
    const tab = { opener: {}, location: { href: "" }, close: vi.fn() };
    vi.stubGlobal("open", vi.fn().mockReturnValue(tab));
    mocks.getArtifactLink.mockResolvedValue(null);

    render(<ViewFileLink documentId="DOC-1" download />);
    fireEvent.click(screen.getByRole("button"));

    expect(await screen.findByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(tab.close).toHaveBeenCalled();
  });

  it("shows the file over the page, without leaving it or opening the row behind", async () => {
    const open = vi.fn();
    const openRow = vi.fn();
    vi.stubGlobal("open", open);
    mocks.getArtifactLink.mockResolvedValue({ url: "https://signed.example/doc", name: "pump.pdf", shownAs: "application/pdf" });
    render(<div onClick={openRow}><ViewFileLink documentId="DOC-1" /></div>);
    fireEvent.click(screen.getByRole("button", { name: "View file" }));

    expect(await screen.findByRole("dialog", { name: "pump.pdf" })).toBeInTheDocument();
    expect(mocks.getArtifactLink).toHaveBeenCalledWith("DOC-1", true);
    expect(screen.getByTitle("pump.pdf")).toHaveAttribute("src", "https://signed.example/doc#navpanes=0");
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(open).not.toHaveBeenCalled();
    expect(openRow).not.toHaveBeenCalled();
  });

  it("asks for one link however often it is clicked, and gives the focus back when the window closes", async () => {
    mocks.getArtifactLink.mockClear().mockResolvedValue({ url: "https://signed.example/doc", name: "pump.pdf", shownAs: "application/pdf" });
    render(<ViewFileLink documentId="DOC-1" />);
    const link = screen.getByRole("button", { name: "View file" });
    link.focus();
    fireEvent.click(link);
    fireEvent.click(link);
    expect(link).toBeEnabled(); // a browser takes the focus off a disabled button

    await screen.findByRole("dialog");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(link).toHaveFocus();
    expect(mocks.getArtifactLink).toHaveBeenCalledTimes(1);
  });

  it("offers the download when the browser cannot show the type, and Retry when the link fails", async () => {
    mocks.getArtifactLink.mockResolvedValueOnce(null).mockResolvedValue({ url: "https://signed.example/doc", name: "list.xlsx", shownAs: null });
    render(<ViewFileLink documentId="DOC-1" />);
    fireEvent.click(screen.getByRole("button"));
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));

    expect(await screen.findByText(/cannot be shown here/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Download" })).toBeInTheDocument();
    expect(screen.queryByTitle("list.xlsx")).toBeNull();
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
