import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

// next/font/google is compiled away by the Next toolchain; under plain vitest
// it has no loader, so stand in with the shape the page consumes.
vi.mock("./landing-fonts", () => ({
  instrumentSans: { variable: "--font-instrument" },
  dmSans: { variable: "--font-dm" },
}));

// Marks what next/link renders: such a link keeps the document, and Google's script in it, on the next page.
vi.mock("next/link", () => ({ default: (props: object) => <a data-keeps-document {...props} /> }));

import Home from "./page";

describe("Home", () => {
  afterEach(cleanup);

  it("shows the public Kairos landing page instead of redirecting visitors", () => {
    render(<Home />);

    expect(screen.getByRole("heading", { level: 1, name: /the plant already knows/i })).toBeInTheDocument();

    // One way in: the header CTA. The duplicate "Sign in" and the footer button were
    // removed, and the hero's primary action is the demo instead.
    const workspaceLinks = screen.getAllByRole("link", { name: /open workspace/i });
    expect(workspaceLinks).toHaveLength(1);
    for (const link of workspaceLinks) expect(link).toHaveAttribute("href", "/login");
    expect(screen.queryByRole("link", { name: /sign in/i })).not.toBeInTheDocument();

    // The hero leads with the recording. Two valid shapes, and which one renders
    // depends only on DEMO_YOUTUBE_URL: with a video configured the CTA scrolls to
    // the in-page player; without one it leaves for the recording, and then it must
    // say so to assistive tech and must not hand the opener a live window reference.
    const demo = screen.getByRole("link", { name: /watch demo/i });
    const href = demo.getAttribute("href") ?? "";
    if (href.startsWith("#")) {
      expect(href).toBe("#demo");
      expect(document.getElementById("demo")).not.toBeNull();
      expect(demo).not.toHaveAttribute("target");
    } else {
      expect(href).toContain("http");
      expect(demo).toHaveAttribute("target", "_blank");
      expect(demo).toHaveAttribute("rel", expect.stringContaining("noreferrer"));
    }

    // …and the path into the page itself is still there, unchanged.
    expect(screen.getByRole("link", { name: /see how it works/i })).toHaveAttribute("href", "#how");
  });

  it("leaves for the sign-in page and the docs with a full page load, so Google's script stays behind", () => {
    const { container } = render(<Home />);
    expect(container.querySelector('a[href="/login"]')).not.toBeNull();
    expect(container.querySelectorAll("[data-keeps-document]")).toHaveLength(0);
  });

  // Readers who did not already know the domain could not tell what Kairos was.
  // The problem and the worked scenario are the fix, so they are load-bearing:
  // if either is dropped the page goes back to answering a question nobody asked.
  it("states the problem and walks one scenario before it makes a product claim", () => {
    render(<Home />);

    const problem = document.getElementById("problem") as HTMLElement;
    expect(problem).toBeInTheDocument();
    // The stakes, plus at least one attributed figure behind them.
    expect(problem).toHaveTextContent(/it is a safety problem/i);
    expect(within(problem).getByText("88%")).toBeInTheDocument();
    expect(problem).toHaveTextContent(/mckinsey/i);

    const how = document.getElementById("how") as HTMLElement;
    expect(how).toBeInTheDocument();
    // Five numbered steps, ending on the refusal — the step people miss.
    expect(within(how).getAllByRole("listitem")).toHaveLength(5);
    expect(how).toHaveTextContent(/a work order is raised on pump p-1101a/i);
    expect(how).toHaveTextContent(/when the evidence is thin, it says so/i);

    // Both must precede the first capability claim in document order.
    const capabilities = document.getElementById("capabilities") as HTMLElement;
    expect(problem.compareDocumentPosition(how)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(how.compareDocumentPosition(capabilities)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  // The brief's five build targets are covered by the capability tabs, whose
  // eyebrows already speak the brief's own vocabulary. A separate coverage
  // section restated all of it, so it was removed — this guards the coverage
  // itself rather than the section that used to duplicate it.
  it("covers every build target the brief named, in the capabilities themselves", () => {
    render(<Home />);
    // The system map below has buttons of the same names.
    const tabs = within(document.getElementById("capabilities") as HTMLElement);

    for (const tab of ["Ingestion", "Expert copilot", "Root cause", "Compliance", "Briefs"]) {
      expect(tabs.getByRole("button", { name: tab })).toBeInTheDocument();
    }

    const panel = document.getElementById("capability-panel") as HTMLElement;

    fireEvent.click(tabs.getByRole("button", { name: "Root cause" }));
    expect(panel).toHaveTextContent(/maintenance intelligence/i);

    // Computer vision and OCR are claimed here and nowhere else. They used to be
    // restated in the capability list below, which is the duplication that list
    // was trimmed to remove — so this is now the only guard on them.
    fireEvent.click(tabs.getByRole("button", { name: "Ingestion" }));
    expect(panel).toHaveTextContent(/universal ingestion/i);
    expect(panel).toHaveTextContent(/vision model/i);
    expect(panel).toHaveTextContent(/OCR/);

    // The regulatory frameworks, stated where they apply. Only the two the demo
    // actually seeds are named as loaded (`backend/scripts/seed_regulations.py`);
    // the rest are named as options, which is what `GET /compliance/frameworks`
    // reports. "Factories Act" is deliberately absent: it appears in the dataset's
    // clause-excerpt document, never as a framework the product can be set to.
    fireEvent.click(tabs.getByRole("button", { name: "Compliance" }));
    expect(panel).toHaveTextContent(/quality and regulatory/i);
    expect(panel).toHaveTextContent(/OISD-117/);
    expect(panel).toHaveTextContent(/ISO 45001/);
    expect(panel).toHaveTextContent(/PESO/);
    expect(panel).not.toHaveTextContent(/Factories Act/i);

    // The work with no screen of its own rides on the tab it belongs to:
    // moc_items runs draft -> pending_approval -> approved and circuit_breaker.check
    // halts the graph write on a z-score (Governance); get_blast_radius walks what a
    // change leaves out of date (Assets). PII-at-export is stated in the FAQ.
    fireEvent.click(tabs.getByRole("button", { name: "Governance" }));
    expect(panel).toHaveTextContent(/management of change/i);
    expect(panel).toHaveTextContent(/spike in corrections/i);
    fireEvent.click(tabs.getByRole("button", { name: "Assets" }));
    expect(panel).toHaveTextContent(/everything downstream/i);
    const section = document.getElementById("capabilities") as HTMLElement;

    // And it does not restate what a tab already says.
    expect(section).not.toHaveTextContent(/computer vision for p&ids/i);

    // And both sections that duplicated the tabs are gone. Nothing may link to
    // them either: a nav cell pointing at a removed anchor is a dead click.
    expect(document.getElementById("scope")).toBeNull();
    expect(document.getElementById("platform")).toBeNull();
    expect(document.querySelector('a[href="#platform"]')).toBeNull();
  });

  it("quotes the measured benchmark figures, including the answer-quality range", () => {
    render(<Home />);

    // benchmark/RESULTS.md is explicit that uncertainty must be quoted rather
    // than a single flattering number, and that grading is deterministic.
    // The chart shows a point estimate, so the interval must still be
    // disclosed in the caption rather than quietly dropped.
    expect(screen.getByText("91%")).toBeInTheDocument();
    expect(screen.getByText("42/46")).toBeInTheDocument();
    // Two: the provenance bar (retrieval read 45/46 on the 2026-10-18 run) and the
    // document-centric KG linkage row (21/21 since the 2026-10-18 OCR release and SOP restore). The
    // asset-centric cut is not published: that query counts test assets too.
    expect(screen.getAllByText("100%")).toHaveLength(2);
    expect(screen.getByText("45/46")).toBeInTheDocument();
    expect(screen.getByText("21 / 21")).toBeInTheDocument();
    expect(screen.getByText("6 / 6")).toBeInTheDocument();
    // Scoped to the <p>: a bare regex also matches every ancestor's textContent.
    expect(screen.getByText(/forty-six domain-expert questions, written against a fixed answer key/i, { selector: "p" })).toBeInTheDocument();
    // Said once on the chart's own sub-label, and explained once in the filled cell
    // at the foot of the section. It used to be in the section intro as well, which
    // made that cell a repeat rather than the explanation.
    expect(screen.getAllByText(/graded by fixed rules/i, { selector: "p" })).toHaveLength(1);
    expect(screen.getByText(/fixed rules, never another model/i)).toBeInTheDocument();
    // The spread is carried by the chart itself, not rounded away in prose.
    expect(screen.getByText("42/46")).toBeInTheDocument();
    expect(screen.getByText(/95% confidence: 80 to 97/i)).toBeInTheDocument();
    // What the chart cannot show: which model answered, and why the misses understate it.
    expect(screen.getByText(/with no fallback/i, { selector: "p" })).toBeInTheDocument();
    // The other harnesses are on the page too, with their real figures.
    expect(screen.getByText("13 / 13")).toBeInTheDocument();
    expect(screen.getByText("0 unsafe")).toBeInTheDocument();
    expect(screen.getByText("F1 0.912")).toBeInTheDocument();
    expect(screen.getByText("F1 0.805")).toBeInTheDocument();
    expect(screen.getByText("−19.9%")).toBeInTheDocument();
    expect(screen.getByText("0% errors")).toBeInTheDocument();
    expect(screen.getByText("No leak signal")).toBeInTheDocument();

    // No invented operational metrics.
    expect(screen.queryByText("98.4%")).not.toBeInTheDocument();
    expect(screen.queryByText("99.9%")).not.toBeInTheDocument();
  });

  it("names all six knowledge-edge properties that make an answer checkable", () => {
    render(<Home />);

    // Scoped to <code>: "confidence" also appears as a gate label in the
    // architecture diagram, and this test is about the property list.
    for (const property of ["valid_from", "valid_to", "authority_level", "document_id", "confidence", "verification_status"]) {
      expect(screen.getByText(property, { selector: "code" })).toBeInTheDocument();
    }
  });

  it("links every problem statistic to its source in a new tab", () => {
    render(<Home />);
    const problem = document.getElementById("problem") as HTMLElement;
    const links = within(problem).getAllByRole("link");
    expect(links).toHaveLength(4);
    for (const link of links) {
      expect(link).toHaveAttribute("href", expect.stringMatching(/^https:\/\//));
      expect(link).toHaveAttribute("target", "_blank");
      expect(link).toHaveAttribute("rel", expect.stringContaining("noopener"));
    }
  });

  it("swaps the capability panel when another capability is selected", () => {
    render(<Home />);
    const tabs = within(document.getElementById("capabilities") as HTMLElement);

    const panel = document.getElementById("capability-panel") as HTMLElement;
    expect(within(panel).getByRole("heading", { name: /told before you ask, but never spammed/i })).toBeInTheDocument();

    fireEvent.click(tabs.getByRole("button", { name: "Field capture" }));

    expect(within(panel).getByRole("heading", { name: /capture that survives a dead zone/i })).toBeInTheDocument();
    expect(tabs.getByRole("button", { name: "Field capture" })).toHaveAttribute("aria-pressed", "true");
  });

  it("swaps the audience panel when another audience is selected", () => {
    render(<Home />);

    const panel = document.getElementById("audience-panel") as HTMLElement;
    expect(panel).toHaveTextContent(/the plant on one screen/i);

    fireEvent.click(screen.getByRole("button", { name: "Compliance officers" }));

    expect(panel).toHaveTextContent(/coverage you can export/i);
  });

  it("renders the FAQ as native disclosure elements so it works without JS", () => {
    const { container } = render(<Home />);

    // One category's questions at a time; the first answer starts open.
    const disclosures = container.querySelectorAll("details");
    expect(disclosures).toHaveLength(7);
    expect(disclosures[0].querySelector("summary")).toHaveTextContent(/what does kairos actually do/i);
    expect(disclosures[0]).toHaveAttribute("open");
  });

  it("switches the FAQ answers when another category is chosen", () => {
    render(<Home />);

    const answers = document.getElementById("faq-answers") as HTMLElement;
    expect(answers).toHaveTextContent(/what does kairos actually do/i);

    fireEvent.click(screen.getByRole("button", { name: "Evidence" }));

    expect(answers).toHaveTextContent(/how was it evaluated/i);
    expect(answers).not.toHaveTextContent(/what does kairos actually do/i);
  });

  it("answers the privacy and security questions, including what is not covered", () => {
    render(<Home />);
    const answers = document.getElementById("faq-answers") as HTMLElement;
    fireEvent.click(screen.getByRole("button", { name: "Data" }));
    expect(answers).toHaveTextContent(/no on-premise inference/i);
    expect(answers).toHaveTextContent(/DPDP Act 2023/);
    fireEvent.click(screen.getByRole("button", { name: "Access" }));
    expect(answers).toHaveTextContent(/never from the request/i);
    expect(answers).toHaveTextContent(/no external penetration test/i);
  });

  it("answers how extracted content is checked, and what is not built yet", () => {
    render(<Home />);
    const answers = document.getElementById("faq-answers") as HTMLElement;
    fireEvent.click(screen.getByRole("button", { name: "Trust" }));
    expect(answers).toHaveTextContent(/how do you know the extracted content is correct/i);
    expect(answers).toHaveTextContent(/marked unverified until a reliability engineer or admin signs it off/i);
    fireEvent.click(screen.getByRole("button", { name: "Rollout" }));
    expect(answers).toHaveTextContent(/connectors report themselves as not implemented/i);
  });

  it("keeps every footer link pointed at a real destination", () => {
    const { container } = render(<Home />);

    const hrefs = [...container.querySelectorAll("footer a")].map((a) => a.getAttribute("href"));
    expect(hrefs.length).toBeGreaterThan(0);
    const allowedExternal = [
      "https://github.com/kr7shnasomani/kairos",
      "https://drive.google.com/file/d/18ZO95MckNtESg-Z2ruRBNnKq6JyB57rP/view?usp=drive_link",
    ];
    for (const href of hrefs) {
      const ok = href === "/login" || href === "/docs" || href === "/" || href?.startsWith("#") || allowedExternal.includes(href ?? "");
      expect(ok, `unexpected footer href: ${href}`).toBe(true);
    }
    // Every external link opens safely.
    for (const a of container.querySelectorAll('footer a[target="_blank"]')) {
      expect(a.getAttribute("rel")).toMatch(/noreferrer/);
    }
  });
});
