# Checking the website by hand

Do this after a large change to the pages. The automated tests prove the logic; only a real browser against real data proves that a page works. Put what you find in
[`status.md`](./status.md#open-work).

**A page that loads is not a page that works.** An earlier sweep opened the list pages, saw no error, and reported the briefs as fine while every brief's own page was failing for
reliability users. Open the detail pages, and do the action the page is for.

**These checks use the live stores.** Looking is free. Signing, approving, promoting and uploading write for good, so do those as the demo user, on the showcase plant.

## Sign in

`http://localhost:3000`, or the live site. The passwords are in `.env`.

| Person | Email | Password variable | Lands on | Cannot open |
|---|---|---|---|---|
| Administrator | `admin@kairos.local` | `KAIROS_SEED_PASSWORD_ADMIN` | `/overview` | |
| Engineer | `engineer@kairos.local` | `KAIROS_SEED_PASSWORD_ENGINEER` | `/overview` | `/system-health` |
| Reliability | `reliability@kairos.local` | `KAIROS_SEED_PASSWORD_RELIABILITY` | `/overview` | `/system-health` |
| Field worker | `field_worker@kairos.local` | `KAIROS_SEED_PASSWORD_FIELD_WORKER` | `/briefs` | `/overview` (except `/overview/coverage`), `/events`, `/rca`, `/compliance`, `/governance`, `/audit`, `/documents`, `/projects`, `/system-health` |
| Compliance | `compliance@kairos.local` | `KAIROS_SEED_PASSWORD_COMPLIANCE` | `/compliance` | `/overview` (except `/overview/coverage`), `/events`, `/rca`, `/governance`, `/documents/ingest`, `/field`, `/system-health` |
| Demo | `demo@kairos.local` | `KAIROS_SEED_PASSWORD_DEMO` | `/overview` | |

Opening a closed page sends you to your landing page. The rules are in `frontend/src/components/use-role.ts`.

**Check who you are before you write down a result.** If a sign-in failed quietly, you are still the previous person:

```bash
agent-browser eval "JSON.parse(atob(localStorage.getItem('kairos-token').split('.')[1]))['custom:role']"
```

## What each page must do

The full page list is in [`FRONTEND.md`](./FRONTEND.md). These are the ones where loading is not enough.

| Page | It works when |
|---|---|
| `/briefs/[id]` | The sources show. On a permit, a second person must sign, and the first person cannot sign twice |
| `/copilot` | A question gets an answer with sources. A question about a pressure limit with weak evidence gets a refusal |
| `/assets` | Filters and pages change the list |
| `/assets/[id]` | The details, the graph and the sensor coverage badge show |
| `/assets/bootstrap` | Confirming an asset records who did it |
| `/documents/ingest` | A new file reaches "complete", and search finds it |
| `/documents/[id]/topology` | The drawing counts as verified only after the last element is confirmed |
| `/documents/compare` | Two documents show their differences |
| `/graph` | The demo opens on `DEMO-P-1101A`; a real account picks an asset. An earlier date shows fewer facts |
| `/rca` | A result takes up to 90 seconds. Every cause names a real document |
| `/compliance/audit-pack` | The pack is a draft until someone signs it |
| `/governance/quarantine` | Reliability can promote an item. An engineer cannot |
| `/governance/moc/[id]` | An engineer can approve. A field worker cannot, nor can whoever asked for the change |
| `/governance/circuit-breaker`, `/overview/cross-site` | With no data, they say so instead of showing examples |
| `/overview/plant-state` | A new state is still there after a reload |
| `/field/voice/[workOrderId]` | The recording becomes text, and lands in quarantine. With the network off: the page opens, the note is saved, and it is sent when the network is back |
| `/field/deviation` | Unread briefs for that equipment are held, and come back when it is resolved |
| `/field/elicitation/[workOrderId]`, `/offboarding/[sessionId]` | The answer lands in quarantine, never in the graph |

For every action, also try it as someone who must be refused.

## On every page

- No error in the browser console.
- No sideways scroll at 375 px and 1440 px wide.
- Light, dark and high contrast are all readable.
- No text straight on the page grey except the page title and the Health and Settings tabs. Paste this in the console; it lists what breaks the rule:

```js
(() => {
  const bg = (e) => { for (; e; e = e.parentElement) { const c = getComputedStyle(e).backgroundColor; if (c !== "rgba(0, 0, 0, 0)") return c; } };
  const main = document.querySelector("main"), page = bg(main), out = new Set();
  const walk = document.createTreeWalker(main, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const p = walk.currentNode.parentElement;
    if (walk.currentNode.textContent.trim() && !p.closest("h1, .sr-only, svg") && p.offsetWidth && bg(p) === page) out.add(p.textContent.trim().slice(0, 80));
  }
  return [...out];
})();
```

## Working with `agent-browser`

- Take a new snapshot after every page change. The old references stop working.
- Take the full snapshot, not `-c`, which leaves elements out.
- A page with an id in its address needs a real id. Ask the API for one.

**Not a bug:** a voice note on a work order that only exists through `/elicitation/trigger` has no asset. The asset comes from the work order event, and there is none
(`backend/workers/voice_transcription.py`).
