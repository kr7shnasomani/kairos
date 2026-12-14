// Runs on the adapter's output (frontend/Dockerfile, stage amplify-build), before it is uploaded to AWS Amplify.
// Works around two open bugs in @aws-amplifygen3/adapter-nextjs 1.1.0, github.com/aws-amplifygen3/amplifygen3:
//   #136  nothing is compressed, so a first visit downloads two to three times more than it should
//   #133  a click to a prerendered page gets HTML instead of page data, so the browser reloads the whole page
// Amplify serves stored files as they are, but it keeps and caches what the page server compressed. So scripts,
// styles, diagrams and prerendered pages come from the page server the first time, and from Amplify's cache after that.
// Throws when the output no longer looks as expected. Delete this file once both bugs are fixed.
import { cpSync, readdirSync, readFileSync, writeFileSync } from "node:fs";

const out = ".amplify";
const must = (ok, what) => {
  if (!ok) throw new Error(`amplify-fixes: ${what}. The adapter changed; read this file's header.`);
};
const manifestPath = `${out}/deployment-manifest.json`;
const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
const server = { target: { kind: "compute", computeName: "default" }, fallback: { kind: "static" } };

const pages = manifest.routes.filter((r) => r.target.kind === "rewrite" && r.target.targetUri.endsWith(".html"));
must(pages.length > 0, "no prerendered pages");
const diagrams = manifest.routes.filter((r) => r.source.endsWith("\\.svg$"));
for (const route of [...pages, ...diagrams]) Object.assign(route, server);

const assets = manifest.routes.findIndex((r) => r.source === "^/_next/static/.*$");
must(assets >= 0, "no route for /_next/static");
manifest.routes.splice(assets, 0, { source: "^/_next/static/.*\\.(?:js|css)$", ...server });
writeFileSync(manifestPath, JSON.stringify(manifest));

// The adapter turns Next's own compression off. The server also needs the documents that /docs is made of.
const serverPath = `${out}/compute/default/server.cjs`;
const code = readFileSync(serverPath, "utf8");
must(code.split('"compress":false').length === 2, "compression setting not found in server.cjs");
writeFileSync(serverPath, `process.env.KAIROS_DOCS_DIR = __dirname + "/docs";\n${code.replace('"compress":false', '"compress":true')}`);
for (const f of readdirSync(process.env.KAIROS_DOCS_DIR).filter((f) => f.endsWith(".md"))) {
  cpSync(`${process.env.KAIROS_DOCS_DIR}/${f}`, `${out}/compute/default/docs/${f}`);
}

console.log(`amplify-fixes: ${pages.length} pages and the scripts go through the page server`);
