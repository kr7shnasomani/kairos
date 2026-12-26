# Real data

The plan for putting real plant data into Kairos. Researched and checked on 26 December 2026. The owner approved it that day. **Stage 1, the code fixes, is done. Nothing is downloaded or loaded yet: each later stage waits for the owner's yes.**

## The answer

No public source has one real plant with its drawings, work orders, sensor readings, manuals and permits, all free to show. Thirteen searches (Kaggle, Hugging Face, GitHub, university archives, utilities, regulators in the US, Europe, India and elsewhere, energy, nuclear) found none, and four second checks lowered the scores of the best finds.

So Kairos gets **five real sites and one set of real manuals**, each under its own name. Together they cover almost every page. **Only sources where a credit is enough** (the owner's rule, 26 December 2026): nothing that needs written permission. They are never joined into one plant, no date is moved, and the invented showcase plant stays, labelled as demo, for what has no real source.

| Real site | What it proves | Score as a full plant |
|---|---|---|
| **Ciniza refinery**, New Mexico, US. The main one | 23 dated pump seal work orders, then a fire. A second pump seal fire at the same refinery eight years later | 6 / 10 |
| **ITC Deer Park terminal**, Texas, US | Readings from the morning a pump failed, alarms that never sounded, a rebuild that skipped the maker's steps | 6 / 10 |
| **Hammerfest LNG**, Norway | The same leak 19 times on five identical turbines, and Norwegian safety rules that apply to them | 6 / 10 |
| **Neyveli power station**, India | A turbine fault polished instead of fixed, which then hit the sister unit. Indian rules, English and Hindi | 4.5 / 10 |
| **Porto metro compressor**, Portugal | Sensor readings, three failures with causes, and a drawing of the same machine | Sensors only |
| **US Bureau of Reclamation manuals** | Two official manuals that disagree, with a written rule for which wins | Manuals only |

## What each one gives

### 1. Ciniza refinery (Giant Industries, later Western Refining)

| Document | What it adds | Use |
|---|---|---|
| [Safety board case study](https://www.csb.gov/assets/1/20/Giant_Case_Study.pdf), 12 pages, 2005 | Work orders on pumps P-5A (16) and P-5B (7), April 2003 to April 2004. The fire of 8 April 2004: six hurt, a valve changed without a change review, the lockout and permit | US government work, credit it. Redraw the valve; leave the photos out |
| [EPA order 2013](https://yosemite.epa.gov/OA/RHC/EPAAdmin.nsf/Filings/B17AB044C2FCCBC285257BAD001BCAD9/$File/Western.pdf), scanned | Five releases in 2012 and 2013. On 10 August 2012 the seal of pump H-P3D blew out and naphtha caught fire | Same. The company neither admitted nor denied it: write "EPA alleged" |
| [EPA order 2009](https://yosemite.epa.gov/OA/RHC/EPAAdmin.nsf/Filings/A82B0B1DF71AC4918525764E006A5343/$File/Western.pdf) and EPA order CAA-06-2019-3316 | An overflow in 2005. Vessels P-V39, P-V41, Z-89-V3 and Z-89-V5 overdue for inspection | Same |
| 29 CFR 1910.119, 29 CFR 1910.147, [40 CFR 68.96](https://www.ecfr.gov/current/title-40/section-68.96) | The rules on process safety, lockout and emergency drills. 68.96 exists in dated versions that really differ | US law, free |

**Tell it correctly.** The pump that burned, P-5B, was the spare. Its last listed order is 15 December 2003. The five orders in the last 90 days are on its sister, P-5A. An investigation of P-5B alone finds nothing recent; looking at the sister finds the pattern. That is what Kairos does. Say "23 work orders", never "23 failures".

### 2. ITC Deer Park terminal

[Safety board report](https://www.csb.gov/assets/1/6/itc_report_-_final_(july_6,_2023).pdf), 100 pages, 2023. US government work, credit it. It fills what Ciniza lacks:

- **Readings on the day**, 17 March 2019: discharge pressure from 80 to 84 psi, then 388 barrels an hour at 9:44. The alarm limits were 130 and 0 psi, so nothing sounded.
- **The history:** a rebuild on 4 December 2018 that did not follow the maker's alignment steps, and a gas detector recommended in the 2014 change review and never fitted.

**Tell it correctly.** Say "the safety board could not find the cause of the pump failure" (page 49). It is one failure, not a repeated one. Nobody was killed. Leave out pictures credited to others.

### 3. Hammerfest LNG

| Document | What it adds | Use |
|---|---|---|
| [Fire report](https://www.havtil.no/contentassets/3391c6686b2b4265abe8585294151335/2020_1862_rapport-equinor-hammerfest-lng-gransking-eng.pdf), 45 pages, and the [order letter](https://www.havtil.no/contentassets/3391c6686b2b4265abe8585294151335/2020_1862_brev-eng-palegg-equinor-hammerfest-lng-gransking-eng.pdf) | 19 leaks on turbines GTG1 to GTG5, 2007 to 2019, then the fire of 28 September 2020 | [Free with credit](https://www.havtil.no/en/contact-us/loose-pages-contact-us/copyright/). Remove the figures on 9 pages that belong to others, and the two pages naming staff |
| [Safety valve report](https://www.havtil.no/contentassets/524c2000efb44216899769f6c3a3123f/2019_427_eng-rev-rapport-equinor-gransking-hammerfest-lng.pdf) and [pump leak report](https://www.havtil.no/contentassets/d7e2661a2fdf41a8850fa3ef279a386d/investigation-report---statoil---hammerfest-lng.pdf) | Heating cables cut to match a drawing, while other drawings showed them on the valve | Text only, no pictures |
| [10 Norwegian clauses](https://www.havtil.no/en/regulations/all-acts/) | Maintenance, procedures, shift change, use of data | Free. Print that the English is unofficial |

**Investigate the leak of 29 August 2017 on GTG1**, which has five sister leaks in the three years before. The 2020 fire has none in that window, by 31 days. Say the filter interval was changed "without an adequate risk assessment", not "without review".

### 4. Neyveli (NLC India)

| Document | What it adds | Use |
|---|---|---|
| Government audit, Report 35 of 2025, [English](https://cag.gov.in/webroot/uploads/download_audit_report/2026/CAG---NLC-India-Limited-2025-English-FINAL-SIGNATORY-10-12-2025-0698c6a3b5d7e42.69686670.pdf) and [Hindi](https://cag.gov.in/webroot/uploads/download_audit_report/2026/CAG---NLC-India-Limited-2025-HINDI-FINAL-PRINT-FILE-10-12-2025-0698c6b04a66800.12514397.pdf) | Turbine Units 1 and 2: rub marks up to 0.08 mm on the thrust collar, where the maker allows 0.015 mm. It was polished instead of machined, and tripped again. Unit 3: a breaker missed its maintenance, then the generator was damaged. Missing trip reports | Free with credit, if accurate and not misleading. Load only the pages used |
| [Power station safety rules 2011](https://cea.nic.in/api/regulation-report/view/en/6d81f809-7928-49c6-a58e-77af7f2b6670) and the 2022 amendment | 12 clauses with test intervals | Published law, free. The 2022 text did not apply to the 2020 failures: never show them as a breach of it |

**Leave out the fires.** Twenty people died in 2020 and the case may still be open. Do not load the tribunal's report: it names victims.

### 5. Porto metro compressor (MetroPT)

The [2022 data set](https://doi.org/10.5281/zenodo.6854240) and [its paper](https://doi.org/10.1038/s41597-022-01877-3), both CC BY 4.0. Unit APU01, one reading a second, and a drawing that names its sensors.

| Failure | Part | From | To |
|---|---|---|---|
| Air leak, a faulty pilot valve | Air dryer | 28 February 2022, 21:53 | 1 March, 02:00 |
| Air leak on a supply pipe | Train systems | 23 March 2022, 14:54 | 15:24 |
| Oil leak that wrecked the compressor | Compressor | 30 May 2022, 12:00 | 2 June, 06:18 |

This replaces MetroPT-3, whose four leaks have no cause and whose drawing cannot be tied to the same unit. If the file disappoints, MetroPT-3 is the fallback.

### 6. Bureau of Reclamation manuals

Chapters only, from the [manual index](https://www.usbr.gov/power/data/fist_pub.html). US government work.

- **The contradiction.** FIST 3-30 (2000) says test transformer thermometers every 3 to 5 years. FIST 4-1B (2024) says 6 years, and says in writing that it overrides the other. Both were on the agency's index saved in March 2026.
- **Old and new version.** FIST 4-1A of 1995 and 2024: air compressor checks go from weekly to quarterly.
- **A general manual.** [Army TM 5-692-1](https://www.wbdg.org/FFC/ARMYCOE/COETM/tm_5_692_1.pdf), on pumps, seals and compressors. Never call it the manual of a Ciniza pump.

## What each page will show

| Page | Real | From |
|---|---|---|
| Assets, hierarchy, graph | About 75 real items | Ciniza, Deer Park, Hammerfest, Neyveli |
| Events, repeats | About 100 dated records | All but the manuals |
| Failure analysis with sister equipment | Yes | P-5B with P-5A; GTG1 with GTG2 to 5; Neyveli 1 with 2 |
| Copilot, sources, refusals | Yes | All |
| Conflicts | Yes | The two manuals; two Hammerfest drawings |
| Document versions | Yes | FIST 4-1A, 40 CFR 68.96 |
| Compliance | Each site against its own country's law | US, Norway, India |
| Scan reading, Hindi | Yes | EPA orders, Hindi audit |
| Drawing, sensor readings | One simple drawing with its sensors | Porto |
| Permits, lockout | Described, no filled-in form | Ciniza |
| Cross-site patterns | No: no public source has two sites within 180 days | Showcase |
| Interviews, voice notes, handovers, briefs | No | Showcase |

Real interviews and control room calls do exist, in US accident files. But private firms typed the transcripts, so reuse is not clearly free, and people died in the best-documented case.

**Always say:** "From the public report, entered by us". We copy the records out of reports. They are not an export from a plant system. **Never say** Kairos would have stopped an accident, and use no company logo.

## Second opinion, 26 December 2026

The owner had another research tool look from zero, without seeing this plan. It also chose Ciniza, the Porto compressor and the excavator work orders, and it also found no single plant with everything. It added ITC Deer Park, now site 2, and one source that needs written permission, left out below.

One point in that research is out of date: it names OISD standards 119 and 125 for pumps and seals. Neither is on OISD's current list.

## Fix first

**Fixes 1 to 9 are done and tested.** Fix 10 waits for the Porto site. "Why" says how it was before. All of this makes Kairos better for any real customer.

Documents already loaded keep the links they have. Fixes 2 and 4 apply to a document when it is read, so an old one gains them only if it is loaded again.

| # | Fix | Why | Where |
|---|---|---|---|
| 1 | Match tags against the asset register, not one fixed shape, in both the reader and the safety gate | Of 13 names from these sites, none is read correctly: 7 are missed (`P-5A`, `GTG4`, `H-P3D`) and 6 are cut (`81-HE-101` becomes `HE-101`). A safety question can pass unchecked, or be refused although the source is there | `services/ner.py:79`, `services/llm.py:97` |
| 2 | Look for tags in the whole document | Only the first 2,000 characters are read | `services/ner.py` |
| 3 | A third group for real sites: ids starting `PUB-`, own search collection, own label "Real public record" | Answers about a real plant must never use invented evidence, and the other way round. Also keeps the benchmark and the showcase reset clear of it | `services/tenant.py` and what uses it |
| 4 | A document links only to equipment on its own site | Documents were once tied to the invented pump EQ-101 | document pipeline |
| 5 | A site or country on each clause | Today every clause applies to every plant | `services/compliance.py` |
| 6 | A document type for incident reports | Filed as an inspection, an accident report would count as proof of inspection | `routers/documents.py` and the upload page |
| 7 | Count repeats from the event's own date, not from today | Old real events never count as repeats | `routers/events.py:265` |
| 8 | Read past 1,000 names and assets | Beyond that, equipment silently stops being found | document pipeline, `services/search_service.py` |
| 9 | A loader that keeps real dates and stores source, page and licence with each record | The showcase loader moves dates to today | new, from `scripts/load_showcase.py` |
| 10 | A file reader for sensor data | Kairos reads a live server or a simulated wave | `backend/connectors/internal/ot/client.go` |

### The compliance clauses were wrong

Kairos showed eight clauses on pumps, vessels, valves and compressors as OISD-117. [OISD's own list](https://oisd.gov.in/oisd-standards), read on 26 December 2026, says 117 is about fire protection at depots and terminals. Two ISO 45001 clauses had numbers the standard does not have (8.2.1 and 10.2.1).

**Fixed in the code, not yet in the live stores.** The eight duties now come from the Indian refinery safety regulations of 2023, by clause and page, and name the current OISD standard for the machine: **240** (rotary equipment), **128** (pressure vessels), **132** (pressure relieving devices). Each clause still covers the same equipment and asks for the same document, so the compliance figures should not move. `python scripts/seed_regulations.py`, in the API container, renames the live clauses in place (`make seed` also touches the user accounts, so do not use it for this). Run it together with the release: the live audit page still asks for the old name.

Two earlier notes were wrong. Standards 119 (pumps) and 120 (compressors) are no longer on OISD's list. The pressure vessel rules of 2016 cover stored gas only, not separators and reactors, so they are not used.

The regulations are written for refineries. The showcase complex has a crude unit and fits; the older benchmark plant is a petrochemical complex and does not strictly.

## Decisions inside this plan

Approving the plan approves these.

1. **Real sites are read, asked about and investigated, never added to.** The demo login keeps everything it can do today on the showcase plant. On a real site it can search, ask and investigate, but nobody files an invented work order or permit against a real refinery.
2. **The rule in [Status](./status.md) changes** from "no real plant's data" to "no real plant's *private* data" while the demo login is open. Everything here is already public.
3. **The invented plants stay.** The showcase covers interviews, handovers, permits and cross-site patterns. The old benchmark set stays as it is, for comparison.

## The order of work

| Stage | What happens | Ends with |
|---|---|---|
| 1. Fixes (done) | Fixes 1 to 9, with tests. No data, no cloud writes | `make check` passes, the old benchmark set gives the same results |
| 2. Files | Download the documents above into one folder. Record source, date, licence and checksum for each | A list for the owner |
| 3. Records | Type out equipment and events by hand, each with its page number. Check every row a second time against the page | Tables the owner can open |
| 4. Ciniza | Dry run, then load that one site. Open every page and look | The owner sees it before the rest |
| 5. The rest | Deer Park first, then Hammerfest, Neyveli, manuals. Porto last, with fix 10 | All real sites live |
| 6. Proof | 40 new questions with answers taken from these documents, plus refusals | New results beside the old, never mixed |

**Stage 4 passes only if** the investigation of P-5B finds the five recent orders on P-5A; the repeat alert shows on P-5A; a question on an unknown limit for P-5A is refused; the 2012 fire is worded as alleged; no answer cites an invented document; and the Indian and Norwegian clauses do not appear.

## Cost and limits

About 26 documents, 500 pages, 75 assets and 100 events.

| | Needed | Free limit |
|---|---|---|
| Search vectors (Jina) | About 0.3 million tokens | 10 million per key |
| Graph (Neo4j) | A few hundred nodes | 200,000 |
| Files (S3) | Under 0.2 GB | 5 GB |
| Reading tags | Under 1 hour | Free trial, no number given |
| Test answers | 100 at about $0.002 | About $0.20 of credit, or nothing on the free model |

Sensor readings stay in a file and are not loaded into a store.

## Later, each behind one step by the owner

| Source | Adds | The step |
|---|---|---|
| [Huldra drawings](https://marketplace.databricks.com/details/e28cb098-aa8c-4ee7-86c2-97faf177b647/Equinor-ASA_PID-and-SCD-of-Huldra) | 20 real P&IDs and an equipment list, the biggest gap. Any use with credit, never sold | A free Databricks account. Test one sheet first |
| [Mining work orders](https://github.com/nlp-tlp/pdl_excavator), five excavators | 5,485 orders in technicians' own words, 2001 to 2008. CC BY 4.0 | None. Load a sample |
| [Heating network, Hannover](https://doi.org/10.5281/zenodo.19496480) | 73 faults with sensor data at 93 stations. CC BY 4.0, dates shifted by the authors | None, a second sensor story |

## Looked at and left out

| Source | Why |
|---|---|
| Milpitas gas terminal, US | The best paper trail, but eight people died, the company was convicted, and its papers have no licence |
| City of Mesa work orders | Recent and large, but the user must pay the city's legal costs for any claim, without limit, and owns nothing built on the data |
| Palisades and Pilgrim nuclear stations | Real repeat failures. The plants' own papers cannot be copied, and it is another industry |
| Numaligarh Refinery fire report, Assam, 2015 | The best Indian document found, but no reuse terms and it names staff. Needs written permission |
| Equinor's own report on the Hammerfest fire; OISD's 99 case studies | Need written permission |
| Moa Point, New Zealand; Winnipeg, Canada | Good files, need written permission |
| Valhall (Cognite) | Non-commercial, no publishing |
| IBM chiller work orders | Real events, but the text and codes were written by a model |
| Chemical Process Safety Bench | At least 3 of its 35 incident answers are wrong. Use its refusal questions only |
| Troll C, Mongstad, Humber, LG Polymers | Usable reserves. More accidents add volume, not coverage |
| Volve, 3W, PID2Graph, PRONTO, FMUCD | Wells, simulated data, a design never built, a test rig, offices |

## Not checked

- The Porto data file has not been opened: its host blocked this network. Its licence, failures and drawing were read in the paper and the public registry.
- Havtil's page does not mention commercial use. Ask in one line before selling anything built on it.
- The Hindi text was compared in a few places only.
- How well Kairos reads the Porto drawing, and Huldra's large sheets, is unknown until one is tried.
- The licence notes are our reading, not legal advice.
