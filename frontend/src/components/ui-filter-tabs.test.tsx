import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { FilterTabs } from "./ui";

const many = Array.from({ length: 12 }, (_, i) => ({ key: i ? `t${i}` : "all", label: i ? `Type ${i}` : "All" }));

describe("FilterTabs as a select", () => {
  afterEach(cleanup);

  it("is filled while a filter narrows the list, like a chosen tab", () => {
    render(<FilterTabs tabs={many} active="t3" onChange={() => {}} label="Entity type" />);
    expect(screen.getByRole("combobox", { name: "Entity type" })).toHaveClass("bg-accent-soft", "border-accent");
  });

  it("is plain when everything is shown", () => {
    render(<FilterTabs tabs={many} active="all" onChange={() => {}} label="Entity type" />);
    expect(screen.getByRole("combobox", { name: "Entity type" })).not.toHaveClass("bg-accent-soft");
  });
});
