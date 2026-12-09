import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import SettingsPage from "./page";

describe("SettingsPage", () => {
  afterEach(() => {
    cleanup();
    document.documentElement.removeAttribute("data-theme");
    document.documentElement.removeAttribute("data-contrast");
  });

  it("shows the two real preferences and no placeholder sections", () => {
    render(<SettingsPage />);

    expect(screen.getByTestId("settings-panel")).toHaveTextContent("Display");
    expect(screen.queryByText("Notifications")).not.toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: "Preference sections" })).not.toBeInTheDocument();
  });

  it("shows each switch's state and follows a change made elsewhere", async () => {
    render(<SettingsPage />);
    const dark = screen.getByRole("switch", { name: "Dark mode" });
    const contrast = screen.getByRole("switch", { name: "High contrast" });
    expect(dark).toHaveAttribute("aria-checked", "false");
    expect(dark).toHaveTextContent("Off");

    fireEvent.click(contrast);
    expect(document.documentElement.getAttribute("data-contrast")).toBe("high");
    // The switch follows the <html> attribute through a MutationObserver, which fires after a microtask.
    await waitFor(() => expect(contrast).toHaveTextContent("On"));

    // The command palette sets the attribute directly; the switch must follow it.
    await act(async () => {
      document.documentElement.setAttribute("data-theme", "dark");
    });
    await waitFor(() => expect(dark).toHaveAttribute("aria-checked", "true"));
    fireEvent.click(dark);
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");
  });
});
