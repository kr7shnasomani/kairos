import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const demo = vi.hoisted(() => ({ on: false }));
vi.mock("@/components/use-role", () => ({ useIsDemo: () => demo.on }));

import { DemoFence } from "./demo-fence";

describe("DemoFence", () => {
  afterEach(cleanup);

  it("hides a write action from the demo account on a real record", () => {
    demo.on = true;
    render(<DemoFence showcase={false}><button>Supersede document</button></DemoFence>);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("keeps it on a showcase record, and for every other account", () => {
    demo.on = true;
    render(<DemoFence showcase><button>On showcase</button></DemoFence>);
    demo.on = false;
    render(<DemoFence showcase={false}><button>Real account</button></DemoFence>);
    expect(screen.getAllByRole("button")).toHaveLength(2);
  });
});
