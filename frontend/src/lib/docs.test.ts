import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

let dir: string;

beforeEach(() => {
  vi.resetModules();
  dir = mkdtempSync(path.join(tmpdir(), "kairos-docs-"));
  process.env.KAIROS_DOCS_DIR = dir;
  mkdirSync(path.join(dir, "implementation"));
  writeFileSync(path.join(dir, "API.md"), "# API\n\nSign in as admin@kairos.local with the key kairos-internal-dev-key.\n");
  writeFileSync(path.join(dir, "DEPLOY.md"), "# Deployment\n\nssh ubuntu@203.0.113.7\n");
  writeFileSync(path.join(dir, "implementation", "status.md"), "# Status\n");
  writeFileSync(path.join(dir, "zzz-new.md"), "# A new document\n");
  writeFileSync(path.join(dir, "notes.txt"), "not markdown");
});

afterEach(() => {
  delete process.env.KAIROS_DOCS_DIR;
});

describe("docs", () => {
  it("publishes only the listed documents: a new or operational file is private until it is added", async () => {
    const { listDocs } = await import("./docs");
    expect(listDocs().map((d) => d.slug)).toEqual(["api"]);
  });

  it("uses the written label, group and summary", async () => {
    const { listDocs } = await import("./docs");
    expect(listDocs()[0]).toMatchObject({ label: "API reference", group: "Reference", summary: "Every REST route: who may call it, what it takes and what it returns." });
  });

  it("returns a listed document's source with sensitive values redacted, and nothing for any other slug", async () => {
    const { getDoc } = await import("./docs");
    const source = getDoc("api")?.source ?? "";
    expect(source).toContain("admin@example.com");
    expect(source).toContain("<dev-internal-key>");
    expect(source).not.toMatch(/kairos\.local|kairos-internal-dev-key/);
    expect(getDoc("deploy")).toBeNull();
    expect(getDoc("status")).toBeNull();
  });

  // Made-up values in the patterns' shapes (203.0.113.0/24 is the documentation range): the real
  // EC2 address, and instance id used to sit here in a public repo.
  it("redacts hostnames, addresses and cloud identifiers", async () => {
    const { redact } = await import("./docs");
    const text = redact("api example-api.duckdns.org web example-web.amplify.app 203.0.113.7 and 127.0.0.1 i-0123456789abcdef0 neo4j+s://0a1b2c3d.databases.neo4j.io");
    expect(text).toBe("api <api-host> web <web-host> <ip> and 127.0.0.1 <instance-id> neo4j+s://<aura-host>");
  });

  it("degrades to an empty site when the folder is not there", async () => {
    process.env.KAIROS_DOCS_DIR = path.join(dir, "missing");
    const { listDocs, docsRoot } = await import("./docs");
    expect(docsRoot()).toBeNull();
    expect(listDocs()).toEqual([]);
  });
});

// The real documents. Skipped where the docs folder is not visible (a build from frontend/ alone).
describe("the published documents", () => {
  const forbidden: [string, RegExp][] = [
    ["a seeded login address", /@kairos\.local/],
    ["a live hostname", /duckdns\.org|amplify\.app/],
    ["a development default credential", /kairos-internal-dev-key|kairos_dev_password/],
    ["an IP address", /\b(?!127\.0\.0\.1\b|0\.0\.0\.0\b)(?:\d{1,3}\.){3}\d{1,3}\b/],
    ["an AWS identifier", /\bi-[0-9a-f]{12,}\b|\barn:aws|\bAKIA[0-9A-Z]{12,}/],
    ["a private key or key file", /BEGIN [A-Z ]*PRIVATE KEY|\.pem\b/],
    ["a Neo4j Aura instance", /\b[0-9a-f]{8}\.databases\.neo4j\.io\b/],
    // Notes for the team and its tooling, not for a reader of the site.
    ["a note for coding agents or a hackathon pitch", /For AI coding agents|[Pp]roblem [Ss]tatement|hackathon|Build Priority/],
    ["a key that looks real", /\b(?:sk-|nvapi-|ghp_|xox[bp]-)[A-Za-z0-9_-]{16,}/],
  ];

  it.skipIf(!existsSync(path.resolve(process.cwd(), "..", "docs")))(
    "carry nothing sensitive after redaction",
    async () => {
      delete process.env.KAIROS_DOCS_DIR;
      const { listDocs, getDoc } = await import("./docs");
      const docs = listDocs();
      expect(docs.length).toBeGreaterThan(5);
      for (const d of docs) {
        const source = getDoc(d.slug)!.source;
        for (const [what, pattern] of forbidden) expect(source, `${d.file}.md still has ${what}`).not.toMatch(pattern);
      }
    },
  );

  // A link to a source file goes to GitHub without being looked up, so a dead one has to fail here.
  it.skipIf(!existsSync(path.resolve(process.cwd(), "..", "backend")))("link only to files that are in the repository", async () => {
    delete process.env.KAIROS_DOCS_DIR;
    const { listDocs, getDoc } = await import("./docs");
    const { resolveHref } = await import("./markdown");
    const slugs = new Set(listDocs().map((d) => d.slug));
    const files = listDocs().flatMap((d) =>
      [...getDoc(d.slug)!.source.matchAll(/\]\(([^)\s]+)\)/g)]
        .map(([, href]) => resolveHref(href, { file: d.file, slugs, diagrams: new Set() }).href)
        .flatMap((href) => /\/kairos\/blob\/main\/([^#]+)/.exec(href)?.[1] ?? []));
    expect(files.length).toBeGreaterThan(5);
    expect(files.filter((f) => !existsSync(path.resolve(process.cwd(), "..", f)))).toEqual([]);
  });

  it.skipIf(!existsSync(path.resolve(process.cwd(), "..", "docs")))("list every page of the website in FRONTEND.md", () => {
    const listed = readFileSync(path.resolve(process.cwd(), "..", "docs", "FRONTEND.md"), "utf8");
    const pages = readdirSync(path.resolve(process.cwd(), "src", "app"), { recursive: true, encoding: "utf8" })
      .filter((file) => path.basename(file) === "page.tsx")
      .map((file) => `/${path.dirname(file).split(path.sep).filter((part) => part !== "." && !part.startsWith("(")).join("/")}`);
    expect(pages.filter((page) => !listed.includes(`\`${page}\``))).toEqual([]);
  });
});
