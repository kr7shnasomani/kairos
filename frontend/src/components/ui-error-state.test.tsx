import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api";
import { ErrorState } from "./ui";

describe("ErrorState", () => {
  afterEach(cleanup);

  it("says what failed and why, with the code apart, and tries again", () => {
    const retry = vi.fn();
    render(<ErrorState title="Could not load the queue" error={new ApiError(503, "The server had a problem (HTTP 503)")} onRetry={retry} />);
    expect(screen.getByRole("alert")).toHaveTextContent("The server had a problem.");
    expect(screen.getByText("Error 503")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(retry).toHaveBeenCalledOnce();
  });

  it.each(["page", "row"] as const)("offers no Retry where the account is not allowed (%s)", (size) => {
    render(<ErrorState size={size} title="Could not load it" error={new ApiError(403, "You do not have access to this (HTTP 403)")} onRetry={() => {}} />);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("is the only error screen: no page writes its own", () => {
    const own = readdirSync("src", { recursive: true, encoding: "utf8" })
      .filter((f) => f.endsWith(".tsx") && !f.includes(".test.") && f !== join("components", "ui.tsx"))
      .filter((f) => />\s*Retry\s*<|Couldn(&apos;|')t load/.test(readFileSync(join("src", f), "utf8")));
    expect(own).toEqual([]);
  });
});
