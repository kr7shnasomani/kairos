# Facts and conflicts: the plan

Written 31 December 2026. Stages 1 to 4 are built and described in Backend ([limits and conflicts](./BACKEND.md#limits-and-conflicts), [briefs](./BACKEND.md#briefs)); they went live with the release of 2 January 2027. Stage 5 is open. When all is built, move what stays true into [Architecture](./ARCHITECTURE.md) and [Backend](./BACKEND.md), and delete this page.

## The gap

Kairos promises that facts in documents go into the graph and that two documents that disagree raise a conflict. Before stage 1, reading a document stores only links: which equipment, people and companies it mentions (`link_to_graph` in `backend/workflows/document_pipeline.py` writes `DOCUMENTED_BY`, `MENTIONS_PERSON` and `MENTIONS_ORGANISATION`). A value such as "maximum operating pressure 16.2 bar" was never stored, so there was nothing to compare. The value conflicts on the live site were loaded by our setup scripts.

What already works and is reused: filing a conflict once, its due date, the change draft that goes with it, approving or rejecting it, the warning on answers, and the two values side by side on the conflict page.

## What it will do

1. **Read the limits a document sets.** Only limits: maximum, minimum, design, rated, set, alarm, trip, and how often something must be done. A test reading ("bearing temperature 53 degC") is not a limit. Storing readings would turn every new test into a conflict.
2. **Store each limit as a fact** on the equipment, with its value, its unit and the sentence it came from, next to the six properties every fact has. It starts unverified.
3. **Compare it** with what other current documents say about the same limit on the same equipment. Units are converted first, so 16.2 bar and 1,620 kPa agree.
4. **Raise one conflict** for each equipment and limit when they differ, with both values, both sources and a change draft.
5. **Flag what still uses the old value.** Every other current document that states it is listed on the change, and its own page says it needs review until it is replaced.

## How it reads a limit

- A plain filter finds the sentences that hold a number, a unit and a limit word, across the **whole** document. In our 498 PDFs that is about 120 lines, so most documents need no model call.
- The free NVIDIA model that already reads documents turns each sentence into equipment, limit, value and unit. It also says whether the value is this document's own or a mention of somebody else's.
- Code then checks the model. The number and the sentence must be in the document word for word, and the equipment must be in that plant's register. Anything that fails is dropped or sent to review.
- Fixed patterns alone would not do. Our own files say "Never run P-1101A below the minimum continuous flow of 120 m3/h" and "The set pressure for PSV-1101 is now 16.8 barg". Patterns written for these would miss the next plant's wording.
- If the model cannot be reached, the step is tried again. If it still fails, the document finishes and says its limits were not read.

## Cases it must get right

| Case | Rule |
|---|---|
| "Revised from 18.5 bar to 16.2 bar" | Only 16.2 is the document's value |
| A procedure that quotes a newer bulletin | The quoted value belongs to the bulletin |
| "HE-3xx series" | Applies to every item of that equipment class at that site, taken from the register |
| An inspection report that repeats an old limit | Listed as using the old value. It does not raise a conflict, because a report sets no limits |
| One document giving two values for one limit | Goes to review, not to the graph |
| Gauge against absolute pressure, or a unit it does not know | Not compared. Never guessed |
| A third document repeating one side of an open conflict | Added to that conflict, no second one |
| A replaced document, or a different plant | Never compared |
| A public record of a real plant | The limit is stored and a difference is shown, but no conflict is filed, because nobody can change a public record |

## Places that must not change by accident

- **Safety refusals.** An unverified fact must never help a safety question past its check.
- **Compliance figures.** Verifying a limit must not count as verifying the whole document as evidence.
- **Coverage figures.** Extra facts from one document must not make equipment look better documented.
- **Search order.** New facts must not push the document that holds the answer off the list.
- **Two inspection reports on one asset** count as a disagreement by the current type rule. Comparing values ends that.

## Order of work

| Stage | What | Done when |
|---|---|---|
| 1 | Read, store and compare limits | The tests below pass |
| 2 | Flag what depends on a changed value | Changing the HE-301 limit lists the procedures and reports that still say 18.5 bar |
| 3 | Briefs: isolation points, device history and similar past permits on a permit; failure history, similar failures and pending changes on a work order; a brief for an alarm | Each promise on the landing page has a test |
| 4 | Attack it, then code review, security audit and ponytail, all GitHub checks, push | Nothing serious open |
| 5 | Read the limits of the documents already stored | Writes to the live graph and tables: a dry run first, then the owner's yes |

Real plant files come after stage 1, so they are read only once.

### Where stage 1 differs from the plan

- **An interval gets no change draft.** How often a job is done is settled on the administrative track.
- **One conflict for each pair of values**, not for each limit. Three documents with three values are two decisions.
- **Equipment the model had to guess goes to a person.** When a document names equipment and the model cannot say which one a limit is for, it waits in quarantine.

### Where stage 2 differs from the plan

- **It reads the documents, not only the stored limits.** The hydrotest procedure calculates with 18.5 bar and sets no limit, so a list of stored limits missed it.
- **Approving the change does not clear the list.** [Architecture](./ARCHITECTURE.md) (Flow C) says the review items are resolved at approval. The papers still give the old value then, so each stays listed until it is replaced.

### Where stage 3 differs from the plan

- **Every kind of brief carries the history, the open conflicts and the unreviewed notes**, not only the permit and the work order, because the landing page says so of all seven.
- **An answer also warns about an old value.** After a change is approved, a Copilot answer whose source still gives the replaced value says so.
- **Failures at other sites are counted, not told.** The words of a work order stay on its own site.
- **Isolation points come only from drawings an engineer has verified.** Without one, the brief says that and asks for them to be taken by hand.

### What stage 4 found

Three rounds of attacks, a check of the last fixes, and two each of the code review, the security audit and the review for simplicity. The serious ones, all fixed and each with a test:

- One engineer could push their own value through alone, by dating a paper years back or by rejecting the change and resolving the conflict.
- A permit read as complete when a drawing covered only some of its equipment, when a boundary could not be read, or when it belonged to other equipment.
- Two plants with a valve of the same name could show each other's history.
- "1 620 kPa" was read as 620 kPa, and "–29 °C" as 29 °C.
- An unchecked value reached a brief through the text of a change.
- A critical alarm was dropped when a small one on the same equipment came first.
- Rejecting a change about one limit could mark a sound limit of another part as wrong.
- A valve named in brackets, or on a boundary written "P-9A/B", was missing from a permit without a word.
- A bulletin issued again with the same value made its change impossible to approve.
- A disagreement about one limit was hidden behind a conflict about a similar one.
- Figures such as "48 barg/150 °C" and "1,20,000 kg/h" were skipped, and the document still counted as fully read.
- Uploading a second copy of the new value gave a person the right to reject the change and so keep their own old value.

Each round found cases that nobody had listed, so the rules themselves are now tested, on hundreds of random situations at every push (`tests/test_safety_rules.py`): no valve of a permit's drawings is left out without a word, a figure is read right or a person hears of it, nobody decides for their own value, and no disagreement in force is hidden or impossible to close.

## How we will know it works

- **The thirteen disagreements we wrote into our own files** (ten in the showcase, three on HE-301 to HE-303) are found without the hand-loaded rows. Target: at least 12 of 13.
- **No more than one false conflict** across all 498 PDFs.
- **Unseen wording:** 20 short passages written differently from our files, with the answers fixed before the first run. Target: at least 16 right and no wrong value stored.
- **By hand:** upload two documents that disagree through the demo login, and see the conflict appear.

If a target is missed, the result is reported as it is. The extractor is not tuned to our own files to reach it.

**Result, 31 December 2026:** all 13 disagreements found, no false conflict, and 18 of 20 unseen passages right with no wrong value stored. During stage 4 seven runs of the same passages gave 17 to 19 of 20, one of them with one wrong value: the model does not answer the same way each time, and they are no longer unseen. The first runs gave 7 of 13 and 9 of 20. How it was measured, and what that says about the 13, is in [`benchmark/RESULTS.md`](../benchmark/RESULTS.md#14-run_limits_evalpy-limits-read-from-documents). The upload by hand has not been done: it writes to the live stores.

**Stage 2, 31 December 2026:** changing the HE-301 limit lists the four documents that still say 18.5 bar: both procedures, the hydrotest procedure and the inspection report. The [figures for all thirteen](../benchmark/RESULTS.md#14-run_limits_evalpy-limits-read-from-documents) are with the others. Measured on the text of the files, not through the live stores.

## Proving it before and after the push

Parts 1 to 5 were run on 31 December 2026 with the owner's yes; [what they found](#what-parts-1-to-5-found). Before that, the graph, the tables and the files were stand-ins written for the tests. This part runs the same code on real databases.

**Two rules.** Nothing is written to a live store in parts 1 to 5. The expected result of every check is written down before it runs, and a miss is reported as it is.

| Part | What happens | Done when | Live data |
|---|---|---|---|
| 1 | Build a throwaway copy of Kairos on the laptop | Every page opens on it, and it refuses to start if any address in its settings is a live store | None |
| 2 | Run the 15 integration test files, which are never run today because they write to the live stores | All pass, or each failure is explained and fixed | None |
| 3 | Run the checks below through the API and the workers, then go through the changed pages on screen, desktop and phone | Each gives the result written beside it | None |
| 4 | Attack the running copy, then security audit, code review and ponytail | One full round finds nothing serious or medium | None |
| 5 | Every GitHub check in Docker, docs, then ask for the push | All green | None |
| 6 | Push, then a small check on the live site | Two demo documents that disagree raise a conflict, the change is approved, and a permit shows the new limit | A few demo records |
| 7 | Stage 5: the documents already stored | The list of changes is read by the owner first, then written | Yes, on its own yes |
| 8 | Real plant files ([Real data](./real-data.md)) | At least one drawing and ten documents that nobody here wrote | Yes, on its own yes |

### Part 1: the copy

- **Real:** Neo4j, Qdrant, Elasticsearch, Redis, Temporal, the permission rules (OPA), the API, the workers and the website, all from the same code that goes live.
- **Stand-ins:** Postgres for Aurora DSQL, a folder for S3, and made-up people for Cognito. They live only in the test setup; the product code does not change. Postgres runs in the mode that also rolls back one of two people who write the same row at once, as DSQL does.
- **Kept apart:** its own names, its own settings file and no AWS sign-in, so it cannot reach live data even by mistake. The paid AI key is left out, so it cannot spend credits.
- **Data:** the invented plant's equipment and history, and about 20 of its documents. The free NVIDIA and Jina services read invented text only.
- **Room:** Docker has 8 GB here, and the copy needs about 5. The local website, API and Elasticsearch are paused while it runs and started again after.
- **At the end** the copy's containers and data are deleted. Only what this plan created is touched.

### Part 3: the checks

| Check | Expected |
|---|---|
| Two documents that disagree are uploaded | One conflict, both values, both sentences, a change draft |
| The same two in the other order, and both at the same moment | The same one conflict |
| A third repeats one value | It joins the conflict |
| The person who brought in a value approves, rejects or resolves for it, also after uploading a second copy | 403 each time |
| Two engineers decide the same change at the same moment | One decision counts, the other is told |
| The change is approved | The old value is closed in every document, the new one is verified, and what still uses the old one is listed |
| The bulletin is issued again before approval | The change can still be approved |
| The change is rejected and the conflict resolved | The old value stands, and only the refused value is marked wrong |
| A permit on equipment with a verified drawing | Every valve and boundary is listed or warned about |
| A permit when the drawing is only partly verified, or its record is missing | The permit says so |
| An unchecked limit | Never in an answer, a safety check or a brief |
| Another plant's login, a read-only login and the demo login | Each sees and changes only what its role allows |
| Neo4j, Elasticsearch or the AI service stops halfway through a document | The document is retried or says what is missing. Nothing is stored twice |

### Part 6: the live check

- The two documents are written to stay in the demo plant, because Kairos never deletes a document.
- Before: the exact records it will add are shown to the owner. Record counts are taken before and after, and nothing outside the demo plant may change.
- After: its conflict, change, permit and brief are removed one by one, by their own numbers. The two documents, their limits and the audit log stay.
- If something is wrong, the earlier version is put back first and the cause is found afterwards.

### What parts 1 to 5 found

The same code on real databases, attacked again and again, showed one root under most faults: **Kairos took what it did not understand as a "no"**. It dropped the row, refused the event, left the valve out or read the page as complete. Fixing one case at a time did not end it, so the rule was turned round: what is not understood is kept, and a person is told. Every fault below is fixed and has a test.

- **Permits:** tags written as lists and ranges (`XVS 203A-C`, `XV-201 TO 205`), a unit number beside a tag, a valve an engineer had rejected, an open flag under another spelling of the tag, figures nobody had checked, and the newest permit of two.
- **Two plants with the same tag:** the tag belonged to the plant that registered it first, so the other plant's events, permits and documents went to the wrong pump or nowhere.
- **Two machines of one plant with the same tag:** events asked which one was meant, and documents and search still took the one registered first, so a limit could stand on the wrong pump.
- **Drawings:** a unit number in words ("UNIT II"), a label nobody had verified, and a drawing that was replaced after the permit was written.
- **Files:** alphabets read as nonsense, number formats that changed a figure, footnote numbers read as part of one ("16¹ bar" as 161 bar), sheets cut off after one cell, comments, text boxes, crossed-out words and filled-in forms that nobody was told about, and small files that kept the reader busy for a very long time.
- **Lists of equipment:** rows that were lost without being named, a tag with a slash or a space, a parent that came later, and ids that another plant uses.
- **Events:** fields Kairos does not have were thrown away, a second alarm of the same number was dropped, and ordinary SAP dates and empty fields were refused.
- **Search:** "nothing found" was the answer when the search itself was down.

### What stays unproven

- The AI reader does not answer the same way each time. That is why a limit starts unverified and a change of an operating limit needs a person.
- Until part 6, the real DSQL, S3, Cognito and Lambda. The local Neo4j is also an older version than the hosted one may be.
- Until part 8, drawings and documents from a plant we did not invent. Our own files hold one drawing.

## What it does not do

- It does not read limits from drawings, or from table layouts whose row and column cannot be told apart in the text.
- It does not read an interval given without a number, such as "annually" or "every shift".
- It does not know every unit. Weights are missing, for example, so the load limit of a crane is not read.
- It does not carry a value over in words: "the second valve is reset to the same pressure" stores nothing for the second valve.
- It does not find an old value that is written in words, or one worked out from it: a hydrotest at 20.35 bar is 110% of 18.5 bar, and is found only because the same document also gives 18.5.
- It does not decide which value is right. A person does, through the change approval.
- It does not compare instructions in words, such as "close the valve first" against "open the valve first".

## Needs the owner

- **Stage 5 and the real files**, each asked for separately.

**Cost:** none. It uses the free NVIDIA model, and needs no new service or package.
