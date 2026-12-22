import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { pageIcon } from "./app-shell";
import { PageHeader } from "./ui";

afterEach(cleanup);

describe("PageHeader", () => {
  it("keeps the description behind the info button and closes it on Escape or an outside press", () => {
    render(<><PageHeader title="Briefs" info="Knowledge pushed to you." /><p>Page</p></>);
    const button = screen.getByRole("button", { name: "About Briefs" });
    const panel = screen.getByText("Knowledge pushed to you.");
    expect(button).toHaveAttribute("aria-expanded", "false");
    expect(button).toHaveAttribute("aria-controls", panel.id);
    expect(panel).toHaveClass("hidden", "print:block");

    fireEvent.click(button);
    expect(panel).not.toHaveClass("hidden");
    fireEvent.pointerDown(panel);
    expect(button).toHaveAttribute("aria-expanded", "true");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(panel).toHaveClass("hidden");
    expect(button).toHaveFocus();

    fireEvent.click(button);
    fireEvent.pointerDown(screen.getByText("Page"));
    expect(panel).toHaveClass("hidden");
  });

  it("takes its icon from the most specific sidebar item that holds the page", () => {
    expect(pageIcon("/overview/coverage")).toBe("chart-pie-slice");
    expect(pageIcon("/overview/cross-site")).toBe("squares-four");
    expect(pageIcon("/governance/moc/MOC-1")).toBe("scales");
    expect(pageIcon("/field/elicitation/WO-1")).toBe("clipboard-text");
    expect(pageIcon("/settings")).toBe("gear-six");
  });

  it("leaves a record's facts on the page, with no button", () => {
    render(<PageHeader title="Pump" lede="P-101, raised 2d ago" />);
    expect(screen.getByText("P-101, raised 2d ago")).not.toHaveClass("hidden");
    expect(screen.queryByRole("button")).toBeNull();
  });
});
