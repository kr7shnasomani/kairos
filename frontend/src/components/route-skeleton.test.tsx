import { readdirSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { describe, expect, it } from "vitest";
import { GENERIC, ROUTES, shapeFor } from "./route-skeleton";

const APP = join(__dirname, "..", "app", "(app)");

/** Every page under (app) as a URL path, with each [param] filled in. */
function routes(): string[] {
  return (readdirSync(APP, { recursive: true }) as string[])
    .filter((f) => f.endsWith(`${sep}page.tsx`) || f === "page.tsx")
    .map((f) => "/" + relative(APP, join(APP, f)).split(sep).slice(0, -1).filter((s) => !/^\(.*\)$/.test(s)).map((s) => (/^\[.*\]$/.test(s) ? "X-1" : s)).join("/"))
    .filter((r) => r !== "/");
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
});
