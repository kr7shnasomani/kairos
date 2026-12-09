// Renders a Markdown document to React elements, never to an HTML string: the site's CSP forbids
// dangerouslySetInnerHTML, and building elements means a stray `<script>` in a doc is only text.
// `marked` does the parsing (tables, task lists, nesting); everything it hands back is walked here.
// The elements carry no classes: `.doc-prose` in globals.css styles them, because a class string on
// every cell of the API reference made that page 1.5 MB.
import Link from "next/link";
import { existsSync } from "node:fs";
import path from "node:path";
import { Fragment, type ReactNode } from "react";
import { marked, type Token, type Tokens } from "marked";
import { GITHUB_URL } from "@/lib/utils";

export type Heading = { id: string; text: string; depth: number };
export type MarkdownContext = {
  /** The document being rendered, relative to docs/ and without ".md" (e.g. "api", or "guides/setup" for a nested file). */
  file: string;
  /** Slugs of every published document, for link resolution. */
  slugs: ReadonlySet<string>;
  /** Diagram ids that have a pre-rendered /diagrams/<id>.svg. */
  diagrams: ReadonlySet<string>;
  /** The docs folder on disk. With it, a link to a repo file the site does not publish goes to GitHub. */
  root?: string;
};

/** GitHub's heading anchor, so links written for the repo view (`#open-decisions`) keep working. */
export function slugify(text: string): string {
  return text.toLowerCase().trim().replace(/[^\p{L}\p{N}\s_-]/gu, "").replace(/\s/g, "-");
}

type Resolved = { kind: "external" | "anchor" | "doc" | "none"; href: string };

/** A repo file the site has no page for, on GitHub; null when it is not in the repo (or the repo cannot be seen). */
function repoHref(target: string, ctx: MarkdownContext): string | null {
  if (!ctx.root) return null;
  const repo = path.resolve(ctx.root, "..");
  // Relative to this document, or written from the repository root ("backend/api/main.py").
  for (const candidate of [path.posix.join("docs", path.posix.dirname(ctx.file), target), target.replace(/^\/+/, "")]) {
    const rel = path.posix.normalize(candidate).replace(/\/$/, "");
    if (rel && !rel.startsWith("..") && existsSync(/* turbopackIgnore: true */ path.join(repo, rel))) return `${GITHUB_URL}/blob/main/${rel}`;
  }
  return null;
}

/** Where a link in a doc should go: a page on the site, the file on GitHub, or nowhere ("none"). */
export function resolveHref(href: string, ctx: MarkdownContext): Resolved {
  if (/^(https?:|mailto:)/.test(href)) return { kind: "external", href };
  if (href.startsWith("#")) return { kind: "anchor", href };
  const [target, fragment] = href.split("#");
  if (target.endsWith(".md")) {
    const clean = (p: string) => p.replace(/^(\.\.\/)+/, "").replace(/^docs\//, "").replace(/\.md$/, "").toLowerCase();
    const slug = [path.posix.normalize(path.posix.join(path.posix.dirname(ctx.file), target)), target]
      .map(clean)
      .find((c) => ctx.slugs.has(c));
    if (slug) return { kind: "doc", href: `/docs/${slug}${fragment ? `#${fragment}` : ""}` };
  }
  const github = repoHref(target, ctx);
  return github ? { kind: "external", href: `${github}${fragment ? `#${fragment}` : ""}` } : { kind: "none", href };
}

function textOf(tokens: Token[] | undefined, fallback = ""): string {
  if (!tokens) return fallback;
  return tokens.map((t) => ("tokens" in t && t.tokens ? textOf(t.tokens as Token[]) : "text" in t ? String(t.text) : "")).join("");
}

function inline(tokens: Token[] | undefined, ctx: MarkdownContext): ReactNode[] {
  return (tokens ?? []).map((t, i) => {
    switch (t.type) {
      case "text":
      case "escape":
        return <Fragment key={i}>{"tokens" in t && t.tokens ? inline(t.tokens, ctx) : (t as Tokens.Text).text}</Fragment>;
      case "strong":
        return <strong key={i}>{inline((t as Tokens.Strong).tokens, ctx)}</strong>;
      case "em":
        return <em key={i}>{inline((t as Tokens.Em).tokens, ctx)}</em>;
      case "del":
        return <del key={i}>{inline((t as Tokens.Del).tokens, ctx)}</del>;
      case "codespan":
        return <code key={i}>{(t as Tokens.Codespan).text}</code>;
      case "br":
        return <br key={i} />;
      case "link": {
        const l = t as Tokens.Link;
        const target = resolveHref(l.href, ctx);
        const children = inline(l.tokens, ctx);
        if (target.kind === "doc") return <Link key={i} href={target.href}>{children}</Link>;
        if (target.kind === "anchor") return <a key={i} href={target.href}>{children}</a>;
        if (target.kind === "external") return <a key={i} href={target.href} target="_blank" rel="noopener noreferrer">{children}</a>;
        return <Fragment key={i}>{children}</Fragment>; // not on the site and not in the repo
      }
      case "image": {
        const img = t as Tokens.Image;
        // eslint-disable-next-line @next/next/no-img-element
        return /^https?:/.test(img.href) ? <img key={i} src={img.href} alt={img.text} /> : null;
      }
      default:
        return null; // inline HTML: dropped, its text content (a separate token) stays
    }
  });
}

type State = { ctx: MarkdownContext; headings: Heading[]; seen: Map<string, number>; lastH2: string };

// A document's own contents list: the page has an "On this page" rail, so listing it there again is noise.
const CONTENTS = /^(table of )?contents$/i;

function blocks(tokens: Token[], s: State): ReactNode[] {
  return tokens.map((t, i): ReactNode => {
    switch (t.type) {
      case "heading": {
        const h = t as Tokens.Heading;
        const text = textOf(h.tokens, h.text);
        const base = slugify(text);
        const n = s.seen.get(base) ?? 0;
        s.seen.set(base, n + 1);
        const id = n ? `${base}-${n}` : base;
        if (h.depth === 2) s.lastH2 = text;
        if (h.depth >= 2 && h.depth <= 3 && !CONTENTS.test(text.trim())) s.headings.push({ id, text, depth: h.depth });
        const Tag = `h${h.depth}` as "h1";
        return <Tag key={i} id={id}>{inline(h.tokens, s.ctx)}</Tag>;
      }
      case "paragraph":
        return <p key={i}>{inline((t as Tokens.Paragraph).tokens, s.ctx)}</p>;
      case "text": // a list item's own text: no paragraph box around it
        return <Fragment key={i}>{inline((t as Tokens.Text).tokens ?? [t], s.ctx)}</Fragment>;
      case "code": {
        const c = t as Tokens.Code;
        const id = /^\W*(\w+)/.exec(s.lastH2)?.[1] ?? "";
        if (c.lang === "mermaid" && s.ctx.diagrams.has(id)) {
          return (
            <figure key={i}>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={`/diagrams/${id}.svg`} alt={`Diagram: ${s.lastH2}. Its Mermaid source follows.`} />
              <details>
                <summary>Mermaid source</summary>
                <pre><code>{c.text}</code></pre>
              </details>
            </figure>
          );
        }
        return <pre key={i}><code>{c.text}</code></pre>;
      }
      case "blockquote":
        return <blockquote key={i}>{blocks((t as Tokens.Blockquote).tokens, s)}</blockquote>;
      case "hr":
        return <hr key={i} />;
      case "list": {
        const l = t as Tokens.List;
        const Tag = l.ordered ? "ol" : "ul";
        return (
          <Tag key={i} start={l.ordered && l.start !== "" && l.start !== 1 ? Number(l.start) : undefined}>
            {l.items.map((item, j) => (
              <li key={j}>
                {item.task && <span aria-hidden="true">{item.checked ? "[x] " : "[ ] "}</span>}
                {blocks(item.tokens, s)}
              </li>
            ))}
          </Tag>
        );
      }
      case "table": {
        const tb = t as Tokens.Table;
        const align = (a: string | null) => (a === "right" || a === "center" ? a : undefined);
        return (
          <div key={i} className="doc-table">
            <table>
              <thead>
                <tr>
                  {tb.header.map((c, j) => <th key={j} data-align={align(c.align)}>{inline(c.tokens, s.ctx)}</th>)}
                </tr>
              </thead>
              <tbody>
                {tb.rows.map((row, r) => (
                  <tr key={r}>
                    {row.map((c, j) => <td key={j} data-align={align(c.align)}>{inline(c.tokens, s.ctx)}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        );
      }
      default:
        return null; // space, block HTML, link definitions
    }
  });
}

export function renderMarkdown(source: string, ctx: MarkdownContext): { content: ReactNode; headings: Heading[] } {
  const state: State = { ctx, headings: [], seen: new Map(), lastH2: "" };
  const content = blocks(marked.lexer(source), state);
  return { content, headings: state.headings };
}
