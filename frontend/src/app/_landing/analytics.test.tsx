import { render } from "@testing-library/react";
import { expect, it } from "vitest";
import { Analytics } from "./analytics";

it("counts the landing page alone, with no notice and no cookie in Europe", () => {
  const w = window as unknown as { dataLayer: IArguments[] } & Record<string, unknown>;
  const { container, unmount } = render(<Analytics id="G-TEST123" />);
  expect(container).toBeEmptyDOMElement();

  const sent = w.dataLayer.map((args) => [...args]);
  expect(sent.map(([command]) => command)).toEqual(["consent", "consent", "js", "config"]);
  expect(sent[0][2]).toMatchObject({ analytics_storage: "granted", ad_storage: "denied" });
  expect(sent[1][2]).toMatchObject({ analytics_storage: "denied", region: expect.arrayContaining(["DE", "FR", "GB", "CH", "NO"]) });

  unmount();
  expect(w["ga-disable-G-TEST123"]).toBe(true);
  render(<Analytics id="G-TEST123" />);
  expect(w["ga-disable-G-TEST123"]).toBe(false);
  expect(document.head.querySelectorAll('script[src*="googletagmanager"]')).toHaveLength(1);
});
