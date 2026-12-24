import { readdirSync, readFileSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { GENERIC, ROUTES, RouteSkeleton, shapeFor } from "./route-skeleton";

const APP = join(__dirname, "..", "app", "(app)");

const files = () => (readdirSync(APP, { recursive: true }) as string[]).filter((f) => f.endsWith(`${sep}page.tsx`));

/** Every page under (app) as a URL path, with each [param] filled in. */
function routes(): string[] {
  return files()
    .map((f) => "/" + relative(APP, join(APP, f)).split(sep).slice(0, -1).filter((s) => !/^\(.*\)$/.test(s)).map((s) => (/^\[.*\]$/.test(s) ? "X-1" : s)).join("/"));
}

describe("route skeletons", () => {
  it("give every page its own outline, not the generic one", () => {
    const pages = routes();
    expect(pages.length).toBeGreaterThan(40);
    expect(pages.filter((r) => shapeFor(r) === GENERIC)).toEqual([]);
  });

  it("keep no entry for a page that no longer exists", () => {
    const pages = routes();
    expect(ROUTES.filter(([re]) => !pages.some((r) => re.test(r))).map(([re]) => re.source)).toEqual([]);
  });

  it("tell a record from a sub-page of the same section", () => {
    expect(shapeFor("/documents/compare")).not.toBe(shapeFor("/documents/DOC-1"));
    expect(shapeFor("/documents/DOC-1/topology")).not.toBe(shapeFor("/documents/DOC-1"));
    expect(shapeFor("/assets/register")).not.toBe(shapeFor("/assets/P-101"));
  });

  // The outline draws the real title and back link, so a renamed page would swap its title on load.
  it("name the page and its parent as the page itself does", () => {
    const pages = routes();
    const wrong = files().flatMap((f, i) => {
      const { title, back } = shapeFor(pages[i]);
      // The header of a brief and of an asset is in a component of its own.
      const own = pages[i] === "/briefs/X-1" ? join(__dirname, "brief-detail.tsx") : /^\/assets\/(X-1|saved)$/.test(pages[i]) ? join(APP, "assets", "[id]", "asset-view.tsx") : null;
      const source = readFileSync(join(APP, f), "utf8") + (own ? readFileSync(own, "utf8") : "");
      const named = !title || title === "Copilot" || source.includes(`title="${title}"`);
      const linked = back ? source.includes(`>${back}</BackLink>`) : !source.includes("<BackLink");
      return named && linked ? [] : [pages[i]];
    });
    expect(wrong).toEqual([]);
  });

  it("draw the real title and back link, or the record's id from the address", () => {
    const { unmount } = render(<RouteSkeleton pathname="/overview/coverage" />);
    expect(screen.getByRole("heading", { name: "Knowledge Coverage" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Overview" })).toHaveAttribute("href", "/overview");
    unmount();
    render(<RouteSkeleton pathname="/documents/DOC%201/topology" />);
    expect(screen.getByRole("heading", { name: "DOC 1" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Document" })).toHaveAttribute("href", "/documents/DOC%201");
  });

  it("leave out the header when the page has drawn its own", () => {
    render(<RouteSkeleton pathname="/overview/coverage" body />);
    expect(screen.queryByRole("heading")).not.toBeInTheDocument();
    expect(screen.getByRole("status", { name: "Loading" })).toBeInTheDocument();
  });
});
