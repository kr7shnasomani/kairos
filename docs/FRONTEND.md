# Frontend

The Next.js website: how it is laid out, how a page reads the API, and the rules that are easy to break. How to run it is in [INFRA.md](./INFRA.md). What the API returns is in [API.md](./API.md).

Next.js 16 (App Router), React 19, Tailwind CSS 4, strict TypeScript.

## Where things are

| Path in `frontend/src` | Holds |
|---|---|
| `app/page.tsx`, `app/_landing/` | The public landing page |
| `app/docs/` | This documentation, rendered from the repository's `docs/` folder. Only the files listed in `lib/docs.ts` are published |
| `app/login/` | Sign in |
| `app/(app)/` | Every page behind sign-in, one folder per address |
| `components/app-shell.tsx` | The frame around those pages: menu, sign-in check, role check |
| `components/ui.tsx`, `ui-card.tsx` | Shared parts: buttons, tables, badges, page headers |
| `components/route-skeleton.tsx` | The outline each page shows while it loads |
| `components/icon.tsx` | The icons. Add a Phosphor one here, never draw an `<svg>` in a page |
| `lib/api.ts` | Every call to the API |
| `lib/types.ts` | The shape of everything the API returns |
| `app/globals.css` | Colours, spacing and shared styles |

## Pages

### Public

| Address | What it is for |
|---|---|
| `/` | The landing page |
| `/login` | Sign in, and the demo button when `NEXT_PUBLIC_DEMO_EMAIL` and `NEXT_PUBLIC_DEMO_PASSWORD` were set at build time. Someone already signed in goes straight to Overview, or to the page they asked for |
| `/docs`, `/docs/[...slug]` | This documentation. Login names, addresses and cloud ids are removed before it is shown. A link to a file the site does not publish goes to GitHub |

### Daily work

| Address | What it is for |
|---|---|
| `/briefs` | A person's briefs, grouped by priority |
| `/briefs/[id]` | One brief: acknowledge it, countersign a permit, rate it, record what happened on the job |
| `/copilot` | Ask a question, get an answer with sources, rate it |
| `/assets` | The equipment list, with open work orders and compliance gaps |
| `/assets/[id]` | One piece of equipment: what is known, other names, place in the plant, a search within it |
| `/assets/register` | Add one, or many from a CSV file |
| `/assets/bootstrap` | Confirm equipment and names found by the system |
| `/events` | All events, with filters and a 14-day chart, and forms to send one |
| `/events/[id]` | One event: its brief, related events, acknowledge it |
| `/field/deviation` | Report something wrong on site. Briefs on that equipment are held until it is settled |
| `/field/voice`, `/field/voice/[workOrderId]` | Record a voice note, free or for one job |
| `/field/elicitation/[workOrderId]` | Answer the questions after a job |

### Finding causes

| Address | What it is for |
|---|---|
| `/rca` | Investigate a failure. Shows each lookup, each cause, and the causes that were dropped and why |
| `/graph` | What is connected to a piece of equipment, today or on a past date, as a drawing and as a list |
| `/overview` | The plant today: figures, alerts, service health |
| `/overview/coverage` | What is known about each piece of equipment, weakest first. Shading compares with the best one |
| `/overview/cross-site` | Failures that repeat on the same kind of equipment at several sites |
| `/overview/plant-state` | Say that a site is in turnaround, shutdown or emergency |

### Documents and people

| Address | What it is for |
|---|---|
| `/documents` | The vault, 100 a page |
| `/documents/[id]` | One document: its versions, what was read from it, replace it, export it without personal data, release or reject a poor scan |
| `/documents/[id]/topology` | Check a drawing, part by part |
| `/documents/ingest` | Upload, and follow the processing. It stops asking after 5 minutes and offers "Check again" |
| `/documents/compare` | Two documents side by side |
| `/projects` | Documents and maintenance per kind of equipment |
| `/offboarding`, `/offboarding/[sessionId]` | Interviews with people who are leaving |

### Assurance

| Address | What it is for |
|---|---|
| `/compliance` | Regulation clauses with no matching document |
| `/compliance/audit-pack` | The evidence for a framework, clause by clause, ready to sign |
| `/compliance/nonconformance` | Conflicts, failed inspections and disputes in one list |
| `/audit` | Who did what, with export |
| `/governance` | Links to the pages below |
| `/governance/conflicts`, `/governance/conflicts/[id]` | Documents that disagree, and settling them |
| `/governance/quarantine` | Facts waiting for a person. `?type=` opens one kind |
| `/governance/moc`, `/governance/moc/[id]` | Changes waiting for approval, with the drafted wording |
| `/governance/sla` | What is past its due date |
| `/governance/timestamp-drift` | Systems whose clocks disagree |
| `/governance/push-volume-gate` | Briefs per person per hour against the limit of six |
| `/governance/circuit-breaker` | Kinds of equipment where learning has stopped |
| `/governance/model-gate` | Scores of the model that finds names and tags, and starting a check |

### System

| Address | What it is for |
|---|---|
| `/system-health` | Live checks of the API, the stores, the plant connectors and, when switched on, the models. A model check is billed |
| `/settings` | Dark mode and high contrast |

A new page also needs a row in `ROUTES` (`components/route-skeleton.tsx`) for its loading outline, and an entry in the menu (`NAV` in `app-shell.tsx`).
The address of a page reaches the server through `src/proxy.ts`, which is how each one gets its browser tab title.

## Reading data

```tsx
const briefs = useFetch(() => getBriefs(), []);
```

1. Put the call in `lib/api.ts`. If the API's shape is awkward, change it there, so pages stay simple.
2. Return `Fetched<T>` and read it with `useFetch` (`lib/use-fetch.ts`). The page then has three states: loading, live, or an error with a retry.
3. If it cannot load, it **throws**. Never return sample data. The app shows real data, an outline, or an error.

- `synthesize()` and `getRcaPack()` return a plain value, so `useFetch` does not catch their errors. The page must.
- Reads and writes give up after 8 seconds, AI answers after 90, uploads after 120. `NVIDIA_NIM_TIMEOUT` on the server must stay under 90.
- The server inside Docker reaches the API at `API_INTERNAL_URL`, the browser at `NEXT_PUBLIC_API_URL`. `API_BASE` picks the right one. Never write an address in code.
- `NEXT_PUBLIC_*` values are fixed when the site is built. Change one, then build again.
- Put every id in a path through `encodeURIComponent`.
- The root layout loads on every page, so nothing it imports may import React Flow. The canvas colours are in `lib/canvas-tokens.tsx` for that reason, and the parts that need React Flow in `lib/graph-theme.tsx`.
- The three drawings (knowledge graph, blast radius, P&ID) share one background, `CanvasGrid`. The first two share one canvas, `components/graph-canvas-frame.tsx` (zoom buttons, Fit, Rearrange, Full screen, and one box size), and one box, `components/graph-card.tsx`: the record the drawing is about is filled, and colour on a line, never on a box, says how far to trust a fact. A P&ID box keeps its outline colour, which is its verification state. Selecting a box on the knowledge graph draws its lines thick, and fades everything it does not touch. It never moves or zooms the view: that is the reader's to do. Every drawing sits on a white card.
- `ViewFileLink` is the one way to open a stored file. It shows a PDF, image or text file in a window over the page, with "Open in new tab" and "Download"; a spreadsheet can only be downloaded.
- `CloseButton` is the "x" of every panel and dialog.
- `BackLink` is the way back to the parent page, on every sub page. An arrow after a link's words is `LinkArrow`, never a typed character: a chevron for a page in the app, the diagonal one for a file in its own tab.

### Things the API says that a page must show

| In the reply | Show |
|---|---|
| `refused: true` | `RefusalCard`, with the sources. Never a softened answer |
| `confidence: null` | "Confidence not reported". It is not 0 |
| `pending_moc` | The open change, above the answer |
| `topology_source: "demo_fixture"` | That this is sample data |
| `status: "pending_moc_approval"` | Waiting for approval. Nothing has changed yet |
| Text from a `delta` event | Only while the answer is being written. The safety check can still refuse it |

A few more choices that look odd without the reason:

- **When a write fails, show the reason the API gave** (`plainError` in `lib/utils.ts`). "Check your connection" is only for a lost connection.
- **On `restart`, throw away the text so far.** Another model is answering, and the two must not be joined.
- **`submitAnswerFeedback()` returns `false` and does not throw.** A rating that fails must not cover the answer.
- **`lib/rca.ts` has sample data (`rcaFor`) for tests only.** Never import it into `api.ts`.
- **"What can you do?" is answered by the page itself** (`metaAnswer`), with no sources, because it is not knowledge about the plant.
- **The suggested Copilot questions** were checked on the live site. Check a new one there before adding it.
- **Levels 1 to 3 are offered only to `reliability` and `admin`** when uploading. The API lowers them for anyone else, and the page then says so (`authority_capped`).

## Signing in and out

Login stores two tokens in the browser, and copies the first to a cookie so pages built on the server can read it. The API is on another site, so a cookie it set itself would not reach the website's server.

There are two ways to end a session. Never remove the tokens by hand.

| Call | When | Clears |
|---|---|---|
| `clearSession()` | The person signs out | Everything saved for them, unsent answers too |
| `expireSession()` | The session ran out | The tokens. Unsent answers stay |

Change user only with a full page load (`leaveTo`). Next.js keeps visited pages in memory, so with a normal link the Back button would show the next person the last one's page.

If the API cannot be reached the person stays signed in and sees a message with a retry.

When a token runs out, all waiting requests share one refresh. If a page built on the server failed for that reason, `error.tsx` refreshes and reloads it once.

The tokens are in the browser's storage and not in an HttpOnly cookie, because the website and the API are on different sites and the cookie would not be sent. That is why the security headers below matter.

## Who can open a page

`components/use-role.ts` is the only place. `ROUTE_ACCESS` lists the pages that are limited, by the start of their address; a page not listed is open to everyone signed in.

| Pages | Open to |
|---|---|
| Briefs, Copilot, assets, graph, handovers, settings | Everyone |
| `/overview/coverage` | Everyone |
| `/field` | Everyone but `compliance` |
| `/compliance`, `/audit`, `/documents`, `/projects` | Staff and `compliance`. `/documents/ingest` is staff only |
| `/overview`, `/events`, `/rca`, `/governance` | Staff |
| `/system-health` | `admin` |

Staff means `engineer`, `reliability` and `admin`. `demo` can open every page.

This only hides pages. The API makes the real decision, so keep the two in step: a page a role can open must not call an API that refuses it. For a button, use `visibleTo(...)` to show it, and `DemoGate` around the
few the demo cannot use.

## Design

- **Colours come from the tokens** in `globals.css`, for example `var(--ink)` or the class `text-ink`. Never write a colour code in a page. Every token has a light and a dark value, and high contrast works on both.
- **The demo video on the landing page** is set by `DEMO_YOUTUBE_URL` in `app/page.tsx`. While it is empty, the button opens `DEMO_FALLBACK_URL`.
- **The landing page has its own tokens**, `--lp-*`. They work only inside `.landing`, and it is light only.
- **Hover** has one effect per kind of control, set in `globals.css`. `components/hover-source.test.ts` fails when a page adds its own:
  - A clickable row or list line: grey (`row-hover`; `DataTable` adds it when it has `onRowClick`, except where `rowOpens` says a row has nothing to open). A table whose rows have a page of their own opens it from anywhere in the row; a link or button inside keeps its own job.
  - A clickable tile, card, option or tag box: light orange (`lp-cell`). A `SourceChip` inside a link gets it by itself.
  - Text inside either never underlines as well. A text link that stands alone does (`hover:underline`).
  - A button: its fill colour (`Button`, `fill-hover`). A choice among boxes: `choiceClass`, which previews the chosen fill.
  - An icon control, menu item, tab or column sorter: `hover:bg-surface-2`, `hover:text-ink` or both.
  - Something that does nothing when clicked: no hover. Nothing scales, slides or changes only its border; `lp-card` is the landing page's.
- **Buttons** are `Button` or `ButtonLink`. Never build one by hand, and never give one its own height: they are 36 px, and smaller beside a page title (32 px, 28 px on a phone, 24 px on a record page), so the title stays the largest thing in its row. On a touch screen the tap area reaches 44 px past the box; the box itself does not grow. On hover they only change colour; nothing slides.
- **Page titles** are short names in Title Case. Its sidebar section's icon sits left of it. An "i" at the top right opens two sentences that say what the page is for; a record's own facts and any warning stay on the page.
- **Everything scales together.** Text, padding, controls and column widths are multiples of one CSS length, `--u`: 1 px on a phone (13 px body text, the smallest that stays readable) up to 1.125 px on a window of 1600 px or more. Page titles and KPI numbers run from 28 to 44 px. The sidebar keeps its size. A table with too little room hides its least important columns or scrolls inside its box; it never cuts a cell.
- **Nothing but a top-level page title sits on the page grey**, together with its buttons, filters, the back link and the Health and Settings tabs. All other text is on a white surface:
  a section with a heading is a `Panel` (`components/ui-card.tsx`), a lone note is a `Card`, a table's title or count goes in its `toolbar`, and a record's own page
  (brief, asset, event, document, conflict, MoC) puts its title, facts and badges in one white card. [`e2e-sweep.md`](./e2e-sweep.md#on-every-page) has the browser check.
- **Write with commas**, not with `·`.
- **`StatusBadge` has a dot only for something live**, like a service or an overdue item. A label such as priority has none.
- **Corners are square.** All radius tokens are 0.
- Parts that cannot run on the server, like the graph, are loaded through `components/lazy.tsx`.
- `globals.css` sets `* { border-color }` outside any layer, so it beats Tailwind's border colours. The landing page is left out of that rule on purpose.

- `.landing` uses `overflow-x: clip`. With `hidden` the header would stop sticking.
- **Charts** need a name (`accessibilityLayer title="..."`) or must be taken out of the Tab order. A test checks this.
- **Guard lists:** `x?.items.length` still fails when `items` is missing. Write `(x?.items ?? []).length`.

| Token | For |
|---|---|
| `--canvas`, `--surface`, `--surface-2` | The page, a card, something inside a card |
| `--ink`, `--muted`, `--line` | Text, quieter text, borders |
| `--accent`, `--accent-fill`, `--on-accent` | The orange, behind a filled button, and the text on it |
| `--accent-soft`, `--accent-on-soft` | A chosen filter, and the text on it |
| `--link` | Something to click. Never the orange |
| `--verified`, `--caution`, `--danger`, `--info`, `--validation` | Confirmed, warning, refused or critical, information, under review |
| `--verified-ink`, `--caution-ink`, `--danger-ink` | Small text in those colours, dark enough to read |

On the landing page, `--lp-accent` is only for large text and fills: it is too light for small text. Use `--lp-accent-text` there, and `--lp-accent-strong` behind small white text.

## Working offline

The service worker (`public/sw.js`) runs only in a production build. In development it would keep serving old files.

- Pages and data come from the network first. The saved copy is used only when there is no network, and is kept per user.
- Only interview answers are queued offline (`lib/idb.ts`). They are sent when the page loads, the network returns or the tab is opened again, and only for the person who wrote them.
- Scripts, styles and pictures are kept apart from the pages (`STATIC`), and only the last 250 used. A build has about 100, so old releases drop out by themselves.
- After a change to `sw.js`, raise the number in `SHELL`, or people keep the old one.
- It is registered with the API's address in its name. A browser holds a worker to the security headers it was installed with, so a new API address needs a new
  worker. The page reloads once when the new one takes over.
- If sending a queued answer fails because of the network or the server, it stays queued. If the API refuses it, it is removed and the person is told.
- Signing in or out empties every saved copy.

## Security headers

`next.config.ts` sets them for every page. Scripts may come only from this site, and the browser may talk only to the API, and to file storage when it is set. `script-src` keeps `'unsafe-inline'` because
Next.js writes small scripts into each page. So never add `dangerouslySetInnerHTML` or an inline event handler.

The only outside frame allowed is YouTube's cookie-less player, and only this site may use the microphone, for voice notes. `lib/security-headers.test.ts` holds the full list.

## Pictures on the landing page

| Files | Made by |
|---|---|
| `public/diagrams/*.svg` | `tools/render_diagrams.sh`, from [DIAGRAMS.md](./DIAGRAMS.md). Edit the text there, never the picture |
| `public/shots/*` | `tools/capture_landing_shots.sh`, from the running app, signed in as the demo account. Name the pictures to take only those: `reliability` (RCA) runs a paid model call and writes to the audit log. The hosted page gets them with the next push to `main` |

## Checking your work

`make test-frontend` runs the tests, and `make lint` the type check and the linter. `.github/workflows/frontend.yml` does all three on GitHub, then builds the site and checks the packages. Pages that show one person's data on the server act as
the development user when there is no token, so test those signed in.

Packages: install only in a container, never with scripts turned on. See [Supply-Chain Security](../README.md#supply-chain-security) in the README.
