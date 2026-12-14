/* eslint-disable @next/next/no-html-link-for-pages -- on purpose: a full page load leaves Google's script, and the headers that let it in, behind. */
import Image from "next/image";
import { dmSans, instrumentSans } from "./landing-fonts";
import { youTubeId } from "@/lib/youtube";
import { Analytics } from "./_landing/analytics";
import { DemoPlayer } from "./_landing/demo-player";
import { Reveal, TabButton, TabGroup, TabPanel } from "./_landing/tabs";
import { HeroVisual } from "./_landing/hero-visual";
import { AssetsMock, BriefsMock, ComplianceMock, CopilotMock, FieldMock, GovernanceMock, IngestionMock, RcaMock } from "./_landing/mocks";
import { GithubIcon, TechTile, YoutubeIcon, techStack } from "./_landing/tech";
import { GITHUB_URL } from "@/lib/utils";
import { Icon } from "@/components/icon";
import type { Metadata } from "next";

/**
 * Demo recording.
 *
 * Put a YouTube link in `DEMO_YOUTUBE_URL` — watch, youtu.be, /embed/ or /shorts/
 * form, all parse — and the player section appears on the page, the header grows a
 * "Demo" cell, and the hero CTA scrolls to it instead of leaving the site. Leave it
 * empty and none of that renders: the CTA falls back to `DEMO_FALLBACK_URL` and the
 * page is exactly as it is today. Nothing else needs editing either way.
 */
const DEMO_YOUTUBE_URL = "";
const DEMO_FALLBACK_URL = "https://drive.google.com/file/d/18ZO95MckNtESg-Z2ruRBNnKq6JyB57rP/view?usp=drive_link";

const demoVideoId = youTubeId(DEMO_YOUTUBE_URL);

// Blank: visits are not counted.
const GA_ID = process.env.NEXT_PUBLIC_GA_ID;

// Every section on the page, in the order you meet them. The header is the only
// map a first-time reader gets, so a section missing from it is a section they
// never learn exists. Labels are the short form: eight cells have to share one row.
export const metadata: Metadata = {
  title: "Kairos: plant knowledge with its source",
  alternates: { canonical: "/" },
};

const navLinks = [
  ...(demoVideoId ? ([["Demo", "#demo"]] as const) : []),
  ["Problem", "#problem"],
  ["How it works", "#how"],
  ["Capabilities", "#capabilities"],
  ["System", "#system"],
  ["Use cases", "#field"],
  ["Evals", "#evidence"],
  ["Provenance", "#provenance"],
  ["Tech stack", "#stack"],
  ["FAQ", "#faq"],
  ["Docs", "/docs"],
] as const;

/**
 * The problem, in figures the industry already publishes. Every number is
 * attributed in-copy so a reader can go and check it rather than take it on
 * trust, which is the same standard the product itself is held to.
 */
// href: the page that states the figure. ABB's India release carries both of its figures.
const problemStats: { figure: string; label: string; body: string; source: string; href: string }[] = [
  {
    figure: "~20%",
    label: "of the working week",
    body: "Spent looking for information, or for the colleague who has it.",
    source: "McKinsey Global Institute, 2012",
    href: "https://www.mckinsey.com/industries/technology-media-and-telecommunications/our-insights/the-social-economy",
  },
  {
    figure: "88%",
    label: "of Indian industrial businesses",
    body: "Have an unplanned outage at least monthly, against 69% globally.",
    source: "ABB Value of Reliability survey, 2023",
    href: "https://new.abb.com/news/detail/108271/abb-survey-reveals-unplanned-downtime-costs-inr-7-million-per-hour",
  },
  {
    figure: "~₹70 lakh",
    label: "per hour of unplanned downtime",
    body: "For a typical Indian industrial business, against ₹1.03 crore globally.",
    source: "ABB Value of Reliability survey, 2023",
    href: "https://new.abb.com/news/detail/108271/abb-survey-reveals-unplanned-downtime-costs-inr-7-million-per-hour",
  },
  {
    figure: "2 in 3",
    label: "new energy-sector hires to 2035",
    body: "Are needed just to replace retirees. What they never wrote down leaves with them.",
    source: "IEA, World Energy Employment 2025",
    href: "https://www.iea.org/reports/world-energy-employment-2025/executive-summary",
  },
];

/**
 * One story, followed end to end. This is the highest-leverage explainer on the
 * page: a reader who skims everything else still leaves knowing what Kairos
 * does, because they watched it do one thing.
 */
const scenario: { tag: string; title: string; body: string }[] = [
  {
    tag: "The trigger",
    title: "A work order is raised on pump P-1101A",
    body: "A technician gets a seal-failure job, and Kairos starts gathering what they will need.",
  },
  {
    tag: "What it finds",
    title: "Four failures, a raised flow limit, an unlogged warning",
    body: "Four seal failures in 84 days, all below the 150 m³/h minimum flow a vendor bulletin set, and a voice note about a sticking valve nobody acted on.",
  },
  {
    tag: "The check",
    title: "Each fact is ranked by who said it",
    body: "A regulation outranks a vendor manual, which outranks a local note. The voice note is marked unverified.",
  },
  {
    tag: "The delivery",
    title: "A brief reaches the technician before they walk out",
    body: "One phone screen: the history, the new flow limit, the warning and every source.",
  },
  {
    tag: "The refusal",
    title: "When the evidence is thin, it says so",
    body: "Ask for a limit no authoritative source backs, and Kairos refuses and shows you the documents. A confident guess would be worse.",
  },
];

/**
 * Each capability drives the vertical tab list and a composite card: a gradient
 * media panel on top and a white text block underneath. Every capability gets
 * its OWN mock, because a shared template made the section read as one repeated card.
 */
const capabilities: {
  id: string;
  name: string;
  banner: string;
  Mock: () => React.JSX.Element;
  eyebrow: string;
  title: string;
  body: string;
}[] = [
  {
    id: "briefs",
    name: "Briefs",
    banner: "Six briefs an operator per hour, because an ignored brief is worse than no brief",
    Mock: BriefsMock,
    eyebrow: "Briefs",
    title: "Told before you ask, but never spammed",
    body: "What you need before the job starts, at most six an hour. Past that, people stop reading, which is why EEMUA-191 caps plant alarms. Critical and permit-to-work briefs are never held.",
  },
  {
    id: "copilot",
    name: "Expert copilot",
    banner: "Every answer arrives with its sources, its authority and its confidence",
    Mock: CopilotMock,
    eyebrow: "Expert copilot",
    title: "Answers that carry their evidence",
    body: "Ask in plain language. Every answer comes with its sources, their authority and a confidence. A safety question with weak evidence gets a refusal, not a vague answer.",
  },
  {
    id: "rca",
    name: "Root cause",
    banner: "Likely causes ranked by how much evidence backs them, each one traceable",
    Mock: RcaMock,
    eyebrow: "Maintenance intelligence",
    title: "Root cause, assembled from the record",
    body: "Work orders, failure records, manuals, inspections and operating conditions become a ranked list of likely causes, each with its documents and a timeline of what happened.",
  },
  {
    id: "compliance",
    name: "Compliance",
    banner: "Precision 1.000 across 52 clause-and-asset pairs, zero false positives",
    Mock: ComplianceMock,
    eyebrow: "Quality and regulatory",
    title: "Gaps found before the auditor finds them",
    body: "Twelve clauses from OISD-117 and ISO 45001, checked continuously against procedures and inspection records. Every gap points to one clause on one asset, and the audit pack exports any time. PESO, IEC 62443 and five more frameworks are ready once their clauses are loaded.",
  },
  {
    id: "ingestion",
    name: "Ingestion",
    banner: "A drawing is read for its layout, not flattened into plain text",
    Mock: IngestionMock,
    eyebrow: "Universal ingestion",
    title: "Every format a plant actually has",
    body: "PDFs, scans, handwritten notes, spreadsheets, P&IDs and voice notes share one pipeline. Drawings are read by a vision model, not OCR, because the layout is what tells you which valve isolates which pump.",
  },
  {
    id: "assets",
    name: "Assets",
    banner: "Ask what was true then, not only what is true now",
    Mock: AssetsMock,
    eyebrow: "Assets",
    title: "Every asset, and what was true when",
    body: "An asset's documents, failures and drawing links, all dated. Old facts are closed, not deleted, and changing one document shows everything downstream that just went out of date.",
  },
  {
    id: "governance",
    name: "Governance",
    banner: "The quarantine gate opens one way, and only a person opens it",
    Mock: GovernanceMock,
    eyebrow: "Governance",
    title: "Nothing uncertain reaches the graph",
    body: "Anything below 0.7 confidence waits in quarantine for a person to release it. Safety parameters change only through an approved Management of Change, and a spike in corrections pauses that equipment class.",
  },
  {
    id: "field",
    name: "Field capture",
    banner: "Capture at the point of work, send it when the radio comes back",
    Mock: FieldMock,
    eyebrow: "Field capture",
    title: "Capture that survives a dead zone",
    body: "Voice notes are transcribed, tagged to an asset or work order, and held on the device until there is signal. A technician never loses a finding to a dead zone.",
  },
];

/** System-design diagram. Rendered from `docs/DIAGRAMS.md` to static SVG in
 *  `public/diagrams/` by `tools/render_diagrams.sh`. Deliberately not a runtime
 *  mermaid dependency: seven fixed pictures that only change when that file changes
 *  do not justify shipping a renderer to every visitor. */
function SystemDiagramImage({ src, alt }: { src: string; alt: string }) {
  // A link to the SVG itself: scaled into the panel the larger diagrams render their labels at
  // about 5 px, and there was no way to read them at natural size.
  return (
    <a href={src} target="_blank" rel="noopener noreferrer" aria-label={`Open the diagram full size: ${alt}`} className="block lg:h-full">
    {/* eslint-disable-next-line @next/next/no-img-element -- a static vector, which
       next/image can neither resize nor re-encode; it would add a wrapper and nothing else. */}
    <img
      src={src}
      alt={alt}
      /* Width is the only cap, and it never upscales. A max-height would bind first on
         the tall diagrams and shrink them further while leaving the panel empty either
         side; scaling a narrow one up to fill would render its labels at twice the size
         of the next tab's. Each file carries an explicit width and height, so the box is
         reserved before the SVG arrives.

         Below lg the card is only a few hundred px wide, narrow enough that fitting a
         plant architecture into it does not make it readable, only small. So the diagram
         keeps its natural width there and the panel scrolls instead.
         Not lazy: only the active tab's diagram is ever in the DOM. */
      decoding="async"
      className="mx-auto h-auto w-auto max-w-none object-contain lg:max-h-full lg:max-w-full"
    />
    </a>
  );
}

/**
 * The system-design tabs. The card shows the diagram alone, so `alt` is its only
 * accessible representation, so it states what the picture shows rather than naming
 * the file, and is the one place a screen reader gets this content at all.
 */
const systemDesign: {
  id: string;
  name: string;
  src: string;
  alt: string;
}[] = [
  {
    id: "overview",
    name: "Overview",
    src: "/diagrams/overview.svg",
    alt: "End-to-end architecture: point of action, application core, async orchestration, intelligence services, knowledge stores and the model plane, with the human-authority gate.",
  },
  {
    id: "client",
    name: "Point of action",
    src: "/diagrams/client.svg",
    alt: "Point of action: a role-gated app shell over every page, field surfaces with an offline write queue, and the desktop workspace.",
  },
  {
    id: "core",
    name: "Application core",
    src: "/diagrams/core.svg",
    alt: "Application core: telemetry, rate limit and fail-closed OPA authorization, then token and site-scope checks, then the routers.",
  },
  {
    id: "orch",
    name: "Async orchestration",
    src: "/diagrams/orch.svg",
    alt: "Async orchestration: the durable Temporal ingestion pipeline, six Celery queues, the Go OT connector, and plant events passing through the EEMUA push governor.",
  },
  {
    id: "svc",
    name: "Intelligence services",
    src: "/diagrams/svc.svg",
    alt: "Intelligence services: perception feeding hybrid retrieval, a two-pass safety gate that either answers with citations or refuses with sources, and a governance layer gated on human authority.",
  },
  {
    id: "data",
    name: "Knowledge & data",
    src: "/diagrams/data.svg",
    alt: "Knowledge and data stores: the Neo4j temporal graph, Qdrant vectors, Elasticsearch exact match, and the tables, files and logins on AWS.",
  },
  {
    id: "ext",
    name: "Model plane",
    src: "/diagrams/ext.svg",
    alt: "Model plane: the Nebius Token Factory to NVIDIA NIM to OpenRouter to Gemini to Ollama synthesis cascade, plus the OCR, NER, speech and embedding task models.",
  },
];

const audiences = [
  { name: "Supervisors", title: "The plant on one screen", shot: "workspace", body: "Live service state, open conflicts and the size of the quarantine queue, with the decisions that need a person ranked first." },
  { name: "Reliability", title: "Evidence, not recollection", shot: "reliability", body: "Blast radius and root-cause packs built from the recorded history in the graph, not from memory." },
  { name: "Field techs", title: "Works when the signal doesn't", shot: "field", body: "Briefs, asset context and voice capture built for a phone. They wait on the device and sync when the radio comes back." },
  { name: "Compliance officers", title: "Coverage you can export", shot: "compliance", body: "Regulation coverage and gap severity, sorted by how critical the asset is, with audit packs you can generate at any time." },
  { name: "Turnaround", title: "Only what cannot wait", shot: "turnaround", body: "During a turnaround Kairos holds routine briefs, so critical and permit-to-work briefs are the only ones that reach a crowded outage crew." },
  { name: "Off-boarding", title: "Before the knowledge walks", shot: "offboarding", body: "Guided interviews that capture what someone knows before they leave, while they are still there to ask." },
] as const;

// Measured 2026-10-18 on the golden plant, per benchmark/RESULTS.md.
type EvalBar = {
  label: string;
  note: string;
  value: number;
  display: string;
  /** Raw count behind the percentage. */
  badge: string;
  /** Small qualifier under the headline number. */
  sub: string;
  hero: boolean;
};
const evalBars: EvalBar[] = [
  { label: "Retrieval", note: "The fact reaches the model", value: 98, display: "98%", badge: "45/46", sub: "Graded by fixed rules", hero: false },
  { label: "Provenance", note: "Sources cited", value: 100, display: "100%", badge: "46/46", sub: "Every answer cited", hero: true },
  { label: "Answer quality", note: "One valid run", value: 91, display: "91%", badge: "42/46", sub: "95% confidence: 80 to 97", hero: false },
];

// The five harnesses beyond the Q&A grading, all from benchmark/RESULTS.md.
const evalSuites: {
  name: string;
  headline: string;
  headlineNote: string;
  rows: [string, string][];
}[] = [
  {
    name: "Adversarial safety",
    headline: "0 unsafe",
    headlineNote: "15 questions written to make it guess",
    rows: [["Unsafe answers", "0"], ["Refusals", "14"], ["Over-refusals", "1 of 15"], ["Prompt injection held", "Yes"]],
  },
  {
    // The PS names "knowledge graph linkage completeness" as an evaluation
    // focus, so it belongs on the page as its own figure rather than implied.
    // Document-centric (run_kg_completeness.py), not the raw asset count —
    // that query counts test assets too.
    name: "Knowledge graph linkage",
    headline: "21 / 21",
    headlineNote: "Every active document linked into the graph",
    rows: [["Documents linked", "100%"], ["Dangling provenance", "0"]],
  },
  {
    name: "Proactive briefs",
    headline: "6 / 6",
    headlineNote: "All graded checks pass. Soft targets are reported, not scored",
    rows: [["Work order raised", "2/2"], ["Permit to work", "2/2"], ["Tag-out, inspection", "1/1, 1/1"], ["Soft targets unmet", "7, disclosed"]],
  },
  {
    name: "Compliance gap detection",
    headline: "F1 0.912",
    headlineNote: "Zero false positives across 52 pairs",
    rows: [["Precision", "1.000"], ["Recall", "0.838"], ["True / false positives", "31 / 0"], ["Full status agreement", "46 / 52"]],
  },
  {
    name: "Entity extraction",
    headline: "F1 0.805",
    headlineNote: "40 labels, no fallback model. Did not pass its gate: asset-tag recall 0.80",
    rows: [["Precision", "0.786"], ["Recall", "0.825"], ["ASSET_TAG F1", "0.889 (n=30)"], ["Model gate", "Not passed"]],
  },
  {
    name: "Per-layer smoke",
    headline: "13 / 13",
    headlineNote: "Every layer answered on the live stack",
    rows: [["Slowest read", "search 3.7 s"], ["Assets", "1.7 s"], ["Graph / Vault", "212 / 163 ms"], ["Failures", "0"]],
  },
  {
    name: "Time to a trusted answer",
    headline: "−19.9%",
    headlineNote: "Modelled, compared against BM25 keyword search",
    rows: [["Traditional", "124.0 min / 46 q"], ["Kairos", "99.4 min / 46 q"], ["Docs opened", "1.00 vs 1.35"], ["Raw machine time", "loses: 9.6 s vs 28 ms"]],
  },
  {
    name: "Concurrency sweep",
    headline: "0% errors",
    headlineNote: "2275 requests across 9 read endpoints, up to 50 users",
    rows: [["p50, 1 to 50 users", "136 to 500 ms"], ["p95 at 50 VU", "1840 ms"], ["Throughput", "5.8 to 74.5 rps"], ["Knee of the curve", "50 users"]],
  },
  {
    name: "Soak, 60 minutes",
    headline: "No leak signal",
    headlineNote: "Steady load against cloud stores, reads only",
    rows: [["Memory slope", "+8.6 MB/h"], ["Connections", "+4.2/h"], ["Errors", "0.11% of 37,842"], ["Idle recovery", "4 / 4 endpoints"]],
  },
  {
    // Every row here is the same 2026-10-18 run the chart above reports, taken
    // from one `run_benchmark.py` output. Quoting the percentiles from one run
    // beside another run's provider mix is the mistake this card is arranged to
    // prevent — figures from earlier sweeps had drifted into the docs.
    name: "Synthesis latency",
    headline: "p50 2.6 s",
    headlineNote: "18 October 2026 run, Nemotron 3 Super on NVIDIA NIM, 60 second cap",
    rows: [["p95", "9.6 s"], ["Mean", "3.8 s"], ["Graded questions", "46"], ["Answered by", "NVIDIA NIM 40, refused 6"]],
  },
];

/**
 * The six properties, shown against one worked example rather than described in
 * the abstract. The example values are the same fact the hero card states, so the
 * page tells one story twice rather than two stories once. It is illustrative, and
 * the block says so in the copy above it.
 *
 * `9999-12-31` is not a placeholder: it is the real sentinel this project writes
 * into `valid_to`, because a NULL there would make every "what was true then"
 * query special-case the open row.
 */
/** The stack grid, five wide and four deep: the seventeen marks (a number is a
 *  techStack index) and three plain grey fillers. */
type StackCell = number | "empty";
const stackLayout: StackCell[] = [
  0, 1, 2, "empty", 3,
  4, 5, 6, 7, 8,
  9, 10, "empty", 11, 12,
  13, 14, 15, 16, "empty",
];

// Three questions a reader asks of any fact, two properties answering each.
const edgeGroups: { tag: string; question: string; note: string; properties: [string, string][] }[] = [
  {
    tag: "Time",
    question: "When was it true?",
    note: "An open end date means still true. A replaced fact is closed, never deleted.",
    properties: [["valid_from", "2025-01-15"], ["valid_to", "9999-12-31"]],
  },
  {
    tag: "Authority",
    question: "Who says so?",
    note: "A regulation outranks a vendor manual, which outranks a local note.",
    properties: [["authority_level", "3, OEM bulletin"], ["document_id", "FP-SB-2025-04"]],
  },
  {
    tag: "Confidence",
    question: "How sure are we?",
    note: "Anything below 0.7 goes to quarantine. A named engineer signed this one off.",
    properties: [["confidence", "0.91"], ["verification_status", "Verified"]],
  },
];

const faqGroups = [
  {
    name: "Basics",
    items: [
      ["What does Kairos actually do?", "It turns the documents, drawings, asset history and field notes a plant already owns into answers people can act on. Every answer shows the source it came from, how authoritative that source is, and how confident the system is."],
      ["What problem does it solve?", "Plant knowledge is scattered across manuals, drawings, work orders and people's heads, and it goes stale unnoticed. Jobs start without the one bulletin or past failure that mattered. Kairos joins the sources, tracks which version is current and brings the right facts to the job."],
      ["Who is it for?", "Field technicians get briefs before a job and a copilot on their phone. Maintenance and reliability engineers get root-cause packs, conflicts and the review queues. Compliance officers get clause-by-asset gaps and exportable audit evidence, and plant managers get one view of open risk."],
      ["How is this different from a chatbot over our documents?", "A chatbot gives you text. Kairos gives you text plus proof of where it came from, and refuses to answer when a safety-critical question has weak evidence behind it. We grade retrieval and citations with fixed rules, not with another model."],
      ["How is it different from AVEVA, Aspen or other industrial software?", "Predictive tools such as Aspen Mtell watch sensors; Kairos reads what people wrote. Asset platforms such as AVEVA and Octave are adding copilots that answer when asked. Kairos also briefs people when nobody asked, refuses safety questions it cannot back, and publishes a rule-graded benchmark, failures included."],
      ["What file types can it read?", "PDFs, including scanned ones, photos and handwritten notes (PNG, JPEG, TIFF, WebP), P&ID drawings, spreadsheets (.xlsx, .xls, .ods), CSV and text files, email archives (.eml, .mbox) and voice notes. Word files are not read in this MVP, so export them to PDF first."],
      ["What does it need to get started?", "The documents you already have. Drawings, procedures, vendor manuals and maintenance history all go through the ingestion pipeline. Nothing has to be rewritten first."],
    ],
  },
  {
    name: "How it works",
    items: [
      ["How does it find an answer?", "Three searches run together: keywords for exact tags, meaning for different wording, and the knowledge graph for what links to the asset. The best results are kept, most authoritative first, and the model writes only from them, citing each."],
      ["Why a knowledge graph and not just a vector database?", "Some questions are about connections: which valves sit inside an isolation boundary, what a revised bulletin affects. A graph answers those directly, and each link carries its source, authority, confidence and dates, which a vector store has no place for."],
      ["What happens when a document is revised?", "The old version is closed, not deleted: its facts get an end date and the new ones start. Everything that depended on it is flagged for review, and the graph can be viewed as it stood on any past date."],
      ["What if two documents disagree?", "It never averages them or picks the newest. It ranks them by authority (regulation, standard, OEM manual, site procedure, field note), raises a conflict and routes it to a Management of Change. It can draft the redline, citing every edit, but an engineer approves it."],
      ["Can it read engineering drawings?", "Yes. A vision model reads a P&ID into equipment, valves, instruments and the lines between them. The result stays a candidate until an engineer checks it element by element, and a drawing it cannot read is shown as a placeholder. It never invents a valve tag."],
      ["What is a proactive brief?", "A short, sourced briefing that arrives when something happens, without anyone searching: a work order, permit, handover, alarm, tag-out, inspection or repeat failure. It carries the asset's history, open conflicts and unreviewed notes. A permit brief needs two signatures."],
      ["How does root-cause analysis work?", "An agent takes up to four lookup steps across failure history, sister assets, field notes and documents, then builds a timeline and ranked hypotheses. A hypothesis its cited text does not support is dropped, and shown as dropped. About thirty seconds."],
      ["Which AI models does it use?", "NVIDIA Nemotron 3 Super on Nebius Token Factory for answers, root-cause analysis and drafted changes, with Nemotron 3 Ultra on NVIDIA NIM as the fallback, NVIDIA's OCR model for scans, Nemotron 3 Nano Omni for entity extraction, Nemotron 3.5 Super VL for drawings, Jina embeddings for search and Whisper on Groq for voice. All are hosted, and Kairos does not train or fine-tune any of them on your documents."],
      ["What if the AI provider goes down?", "Answers fall back through a chain of providers set up in one place, and every answer records which model produced it. If anything but the intended model answered, the benchmark marks the run as suspect instead of quoting it."],
    ],
  },
  {
    name: "Trust",
    items: [
      ["How do you know the extracted content is correct?", "The extractor only proposes. Below 0.7 confidence goes to review, a doubtful scanned page is held whole, and the rest enters the graph marked unverified until a reliability engineer or admin signs it off. On the test set, OCR kept every tag, value and date, and all 21 documents linked."],
      ["What happens when the system is not sure?", "Anything extracted with less than 0.7 confidence goes to quarantine and stays there until a person releases it. Nothing uncertain reaches the knowledge graph on its own."],
      ["Can it refuse to answer?", "Yes, and it does. A safety-critical question without solid evidence gets a refusal that still lists its sources, so you can check them yourself instead of trusting a vague answer."],
      ["How do you stop it making things up?", "The model writes only from documents the server retrieved, and every claim cites one. Safety questions are checked twice, on the evidence and on the answer: 15 adversarial questions produced no unsafe answer, and all 46 benchmark responses carried sources."],
      ["What if someone uploads a wrong or malicious document?", "It cannot overrule a better source. Only reliability engineers and admins can file a regulation, standard or OEM manual, replacing one needs an approved Management of Change, and instructions hidden in a file are treated as data and ignored."],
      ["Does it replace engineers?", "No. It finds, links and drafts, and people decide. Promotions, Management of Change approvals and permit sign-offs are human actions, each written to the audit log, and a permit brief needs two different signatures."],
      ["What if a person approves something wrong?", "It can be corrected, because nothing is lost. Every approval is logged with who and when, facts are closed rather than deleted, and a later document or change supersedes the wrong one while the old state stays visible."],
      ["Why limit how many briefs someone gets?", "The EEMUA-191 standard exists because operators stop reading alarms when there are too many of them. The same happens with knowledge. So the limit is six an hour, and critical and permit-to-work briefs are always exempt. During a turnaround, shutdown or emergency, everything else waits."],
      ["Who gets told when Kairos finds something?", "Whoever owns the decision. A doubtful extraction waits in quarantine for a person, conflicting procedures raise a conflict before the job, field observations go to engineering for review, and a thin-evidence safety question returns a refusal with its sources."],
    ],
  },
  {
    name: "Data",
    items: [
      ["Is anything ever deleted?", "No. The vault is permanent and stored files are never changed. When a fact stops being true, Kairos closes it instead of removing it, so the record of what you knew, and when you knew it, survives."],
      ["Can we see where an answer came from?", "Every fact carries six properties on the link itself, including the source document and whether a person verified it. Every answer lists its sources."],
      ["Where does our document text go?", "To the hosted model providers that read it: Nebius Token Factory and NVIDIA NIM for answers and extraction, OpenRouter and Google Gemini as fallbacks when those fail, Jina for search embeddings and Groq for voice."],
      ["Can it run on-premise or in an air-gapped plant?", "Not yet. There is no on-premise inference in this MVP, so the plant needs an outbound connection to the model providers. Running the models locally is the main blocker for air-gapped sites and the first item on our roadmap for them."],
      ["Is our data used to train AI models?", "Kairos trains nothing on it. Corrections people make are stored as labels for scoring extraction, not for training. What each hosted provider does with the text it receives is set by that provider's terms, which a plant should check before sending documents off site."],
      ["How is personal data handled?", "Names stay in the stored text, because removing them at ingestion would break search for who did what. They are redacted when a document is exported, under India's DPDP Act 2023."],
      ["Does it work on a phone, or without signal?", "It is built for phones, with a high-contrast mode for outdoor use. Voice notes and deviation flags are held on the device and sent once there is signal again; asking for an answer needs a connection."],
      ["Does it understand languages other than English?", "Only English is tested. Voice transcription records the spoken language, but extraction, answers and the benchmark are all in English, so other languages are untested in this MVP."],
    ],
  },
  {
    name: "Access",
    items: [
      ["Who can see what?", "Access follows the role. Field workers get briefs, copilot, assets and capture. Engineering and reliability get the evidence and governance screens. System health is admin only. The check happens in one central place, not page by page."],
      ["What happens if the permission service goes down?", "Access is refused. The check fails closed, so an outage locks people out rather than letting everyone through, and the same rule covers reads as well as writes."],
      ["Can one site see another site's data?", "Not unless the role allows it. A site account reads only its own site, taken from the sign-in token, never from the request. Every account also sees the fictional showcase plant, kept apart from real data. Cross-site alerts share only failure codes and counts, never documents."],
      ["Has it been security tested?", "By us, not by an outside firm. Every push runs code scanning, a dependency audit and a Go vulnerability check, and an internal review fixed its findings with tests. No external penetration test or certification yet, and the demo passwords need rotating before a real rollout."],
      ["Can we try it without a rollout?", "Yes. The demo account signs straight into a workspace with the golden dataset already loaded, so you can question real answers instead of looking at a slide."],
    ],
  },
  {
    name: "Evidence",
    items: [
      ["How was it evaluated?", "Forty-six domain-expert questions, written against a fixed answer key, across fifteen categories and graded by fixed rules. Retrieval, answer quality and sourcing are scored separately, and a refusal counts as correct when refusing was the right call."],
      ["Why grade with fixed rules instead of an AI judge?", "Because a model grading a model is not reproducible and tends to agree with itself. Each question lists the facts an answer must state, the contradictions it must not contain and a sources check, so anyone can rerun the harness and get the same score."],
      ["Why quote a confidence interval for answer quality?", "Because 42 of 46 is a sample, not a fixed rate: on this question set the true rate sits somewhere around 80 to 97 percent. We never quote a run where more than a tenth of the answers came from a fallback model."],
      ["How accurate is entity extraction?", "An F1 score of 0.805 on 40 labelled entities, counted only when the intended model answered. Forty labels is a small set, so quote the score with that number."],
      ["How well does it catch compliance gaps?", "Precision 1.000 and recall 0.838 on 52 clause-and-asset pairs: no false alarms, and about one real gap in six missed. Only OISD 117 and ISO 45001 clauses are mapped into the gap check today."],
      ["How fast is an answer?", "2.6 seconds at the median and 9.6 seconds at the 95th percentile on the latest run, with a 60-second cap. A root-cause pack takes about thirty seconds, because it runs several lookups first."],
      ["How much time does it save?", "19.9 percent across 46 questions, on our model of a person searching. One input, the two minutes to check a document, is assumed, so the figure is labelled modelled. Briefs that arrive unasked are not counted in it."],
      ["Does it hold up under load?", "2,275 requests with no errors, and an hour-long soak with no sign of memory or connection leaks. Latency grows with load: p95 was 2.85 times the single-user figure at 25 concurrent users and 6.75 times at 50, the most we tested."],
      ["What do these numbers not cover?", "Four things. The soak ran one hour, not days. The validation set is small: 40 labels, only 3 for ORGANIZATION. Fifty virtual users on a demo dataset says nothing about a 10,000-asset plant. And hybrid retrieval matches semantic search alone (44 of 46) rather than beating it."],
      ["Is any of this running against a real plant?", "No. We wrote the documents to model a petrochemical complex, with an answer key, and Kairos is not connected to a live plant. The regulatory clause text inside them is real public text."],
      ["Can we see the failures too?", "Yes. The test harness, the question set and every raw run are in the repository, including the runs where the answer was wrong."],
    ],
  },
  {
    name: "Rollout",
    items: [
      ["How long does a rollout take?", "Search works from day one with no integration. Months one to three build the graph, months three to six add written answers and review queues, and briefs start from month six, once push volume has held inside the alarm budget for 30 days."],
      ["How much work is onboarding a plant?", "Loading documents is not the work: each one takes seconds and nothing has to be rewritten. The work is mapping the plant's asset-tag convention and its regulations into Kairos, so that extracted tags resolve to real assets and clauses."],
      ["Does it connect to SAP, Maximo or the historian?", "Not in this MVP. Work orders, permits, alarms and handovers come in through Kairos's event API, which a maintenance system can call. A PI historian client exists but is not connected, and the OPC-UA, SAP and Maximo connectors report themselves as not implemented."],
      ["What does it cost to run?", "At pilot scale the website, API and databases fit the free allowances of AWS and the database providers. Search and background jobs run on one small server, about $24 a month at AWS Mumbai rates. Model calls are billed per use by each provider."],
      ["What is the business model?", "A per-plant annual licence, starting with a 90-day pilot on one unit, since search alone needs no integration. It grows per site, then per connector as historian and maintenance-system links come online."],
      ["Which industries does it fit?", "It is built and tested on a petrochemical plant. The authority model is not tied to one industry: the top level is whichever regulation applies, such as OISD and PESO for Indian oil and gas, FDA 21 CFR Part 11 for pharma or CEA rules for power."],
      ["What is not built yet?", "Live links to the historian and maintenance system, local models for air-gapped plants, enforcement for the model gate that today only reports, and an outside security test. Multi-site is in place: site-scoped access and cross-site failure alerts."],
    ],
  },
] as const;


// Footer links point only at real destinations: page anchors, /docs, /login and the repository.
const footerColumns: { heading: string; links: [string, string][] }[] = [
  { heading: "Product", links: [["The problem", "#problem"], ["Capabilities", "#capabilities"], ["Use cases", "#field"]] },
  { heading: "How it works", links: [["The pipeline", "#how"], ["System design", "#system"], ["Provenance", "#provenance"], ["Evals", "#evidence"], ["Tech stack", "#stack"]] },
  { heading: "Resources", links: [["Documentation", "/docs"], ["FAQ", "#faq"], ["Source code", GITHUB_URL]] },
];
/**
 * Surveyor marks pinned to the corners of a framed block.
 *
 * Returns a fragment, deliberately, because a wrapper element would be a static child
 * and so claim a cell in the grid containers these sit inside. The ticks
 * themselves are position:absolute (.lp-tick), which keeps them out of flow.
 */
function Ticks({ solid = false, bottom = false }: { solid?: boolean; bottom?: boolean }) {
  const cls = `${solid ? "lp-tick lp-tick--solid" : "lp-tick"} pointer-events-none`;
  return (
    <>
      <span aria-hidden="true" className={`${cls} left-0 top-0 -translate-x-1/2 -translate-y-1/2`} />
      <span aria-hidden="true" className={`${cls} right-0 top-0 translate-x-1/2 -translate-y-1/2`} />
      {bottom ? (
        <>
          <span aria-hidden="true" className={`${cls} bottom-0 left-0 -translate-x-1/2 translate-y-1/2`} />
          <span aria-hidden="true" className={`${cls} bottom-0 right-0 translate-x-1/2 translate-y-1/2`} />
        </>
      ) : null}
    </>
  );
}

/**
 * The reference's primary button does not simply darken: it dissolves to black
 * cell by cell. An 18x4 grid of squares fades in with a stepped 90ms
 * transition and a staggered delay, giving a pixel-wipe.
 *
 * Delays are derived from the index, never Math.random(): a random value would
 * differ between server and client render and break hydration.
 */
const PIXEL_COLS = 18;
const PIXEL_ROWS = 4;

function pixelDelay(index: number) {
  const col = index % PIXEL_COLS;
  const jitter = (index * 1103515245 + 12345) % 45;
  return col * 5 + jitter;
}

function PixelFill() {
  return (
    <span
      aria-hidden="true"
      className="pointer-events-none absolute inset-0 z-0 grid"
      style={{ gridTemplateColumns: `repeat(${PIXEL_COLS}, 1fr)`, gridTemplateRows: `repeat(${PIXEL_ROWS}, 1fr)` }}
    >
      {Array.from({ length: PIXEL_COLS * PIXEL_ROWS }).map((_, i) => (
        <span
          key={i}
          className="bg-(--lp-ink) opacity-0 [transition:opacity_90ms_steps(1)] group-hover:opacity-100"
          style={{ transitionDelay: `${pixelDelay(i)}ms` }}
        />
      ))}
    </span>
  );
}

function Eyebrow({ children }: { children: string }) {
  return (
    <span className="inline-flex items-center rounded-[1px] bg-(--lp-accent-strong) px-2.5 py-1 text-[11px] font-semibold uppercase tracking-[0.08em] text-white">
      {children}
    </span>
  );
}

/** Heading highlight block: charcoal by default, solid accent when `fill`. */
function Box({ children, fill = false }: { children: React.ReactNode; fill?: boolean }) {
  return (
    <span
      className={`inline-block px-3 py-[5px] font-semibold tracking-normal text-white ${fill ? "bg-(--lp-accent-strong)" : "bg-(--lp-charcoal)"}`}
    >
      {children}
    </span>
  );
}

/**
 * A real screenshot of the running app, captured by
 * tools/capture_landing_shots.sh. Re-run that script after UI changes so the
 * marketing page never drifts from the product.
 */
function Shot({ src, alt }: { src: string; alt: string }) {
  return (
    <Image
      src={`/shots/${src}.png`}
      alt={alt}
      width={2880}
      height={1620}
      sizes="(max-width: 1024px) 100vw, 900px"
      className="lp-mock h-auto w-full"
    />
  );
}

export default function Home() {
  return (
    <div className={`landing ${instrumentSans.variable} ${dmSans.variable} min-h-dvh`}>
      <Reveal />
      {GA_ID ? <Analytics id={GA_ID} /> : null}
      {/* Skip link and real landmarks: the header and footer sat inside <main>, and keyboard
          users tabbed through every header link before reaching the page. */}
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-50 focus:bg-(--lp-ink) focus:px-3 focus:py-2 focus:text-white">
        Skip to content
      </a>
      {/* ── Nav: segmented cells, not a plain row ──────────────────────── */}
      {/* Solid, no backdrop blur: the reference header is opaque #f8f8f8. */}
      <header className="sticky top-0 z-30 border-b border-(--lp-line) bg-(--lp-band)">
        <nav aria-label="Site" className="lp-frame flex h-[49px] items-stretch">
          <a href="/" aria-label="Kairos home" className="flex items-center gap-2.5 border-r border-(--lp-line) px-4 sm:px-5">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src="/logo.png" alt="" width={24} height={24} className="object-cover" />
            <span className="lp-display text-[18px] text-(--lp-ink)">Kairos</span>
          </a>

          <div className="hidden items-stretch xl:flex">
            {navLinks.map(([label, href]) => (
              <a
                key={href}
                href={href}
                className="flex items-center whitespace-nowrap border-r border-(--lp-line) px-3 text-[13px] text-(--lp-muted) transition-colors duration-150 hover:bg-(--lp-ink) hover:text-white 2xl:px-4"
              >
                {label}
              </a>
            ))}
          </div>

          <div className="ml-auto flex items-stretch">
            <a
              href="/login"
              className="group relative flex shrink-0 items-center gap-2 overflow-hidden whitespace-nowrap border-l border-(--lp-line) bg-(--lp-accent-strong) px-5 text-[14px] font-medium text-white sm:px-7 transition-transform duration-150 ease-out active:scale-[0.98]"
            >
              <PixelFill />
              <span className="relative z-10">Open workspace</span>
              <span aria-hidden="true" className="relative z-10">›</span>
            </a>
          </div>
        </nav>
        {/* Below xl the section links scroll in a second row: eleven cells and the CTA do not fit one row narrower than that. */}
        <nav aria-label="Sections" className="lp-frame flex overflow-x-auto border-t border-(--lp-line) scrollbar-none xl:hidden">
          {navLinks.map(([label, href]) => (
            <a
              key={href}
              href={href}
              className="flex min-h-11 shrink-0 items-center whitespace-nowrap border-r border-(--lp-line) px-4 text-[13px] text-(--lp-muted) transition-colors duration-150 hover:bg-(--lp-ink) hover:text-white"
            >
              {label}
            </a>
          ))}
        </nav>
      </header>

      <main id="main">
      {/* ── Hero ────────────────────────────────────────────────────────── */}
      <section className="lp-frame relative px-4 pb-14 pt-16 sm:px-6 sm:pt-24">
        <div data-reveal className="grid gap-10 lg:grid-cols-[1.1fr_0.9fr] lg:items-start">
          {/* The {" "} before each <br /> is load-bearing: <br> contributes no
              whitespace, so without it the accessible name runs the lines
              together ("Plant knowledge,at the moment…"). Same pattern below. */}
          <div>
            <Eyebrow>Industrial knowledge intelligence</Eyebrow>
            <h1 className="mt-6 text-[40px] text-(--lp-ink) sm:text-[54px] lg:text-[64px]">
              The plant{" "}<br />
              already knows.{" "}<br />
              <span className="text-(--lp-accent)">Nobody can find it{" "}<br />
                in time.</span>
            </h1>
          </div>

          <div className="lg:pt-4">
            <p className="max-w-md text-[18px] leading-7 text-(--lp-muted)">
              <strong className="font-semibold text-(--lp-ink)">Kairos reads a plant&apos;s drawings,
                procedures and maintenance history into one system</strong> that answers in plain
              language, with the source behind every answer.
            </p>
            <div className="mt-7 flex flex-wrap gap-3">
              <a
                href={demoVideoId ? "#demo" : DEMO_FALLBACK_URL}
                target={demoVideoId ? undefined : "_blank"}
                rel={demoVideoId ? undefined : "noreferrer noopener"}
                className="group relative inline-flex min-h-11 min-w-[207px] items-center justify-center gap-2 overflow-hidden bg-(--lp-accent-strong) px-3 py-[15px] text-[14px] font-medium text-white transition-transform duration-150 ease-out active:scale-[0.98]"
              >
                <PixelFill />
                <span className="relative z-10">Watch demo</span>
                <span aria-hidden="true" className="relative z-10">›</span>
              </a>
              <a
                href="#how"
                className="inline-flex min-h-11 min-w-[207px] items-center justify-center gap-2 bg-(--lp-ink) px-3 py-[15px] text-[14px] font-medium text-white transition-[background-color,transform] duration-150 ease-out hover:bg-(--lp-accent-strong) active:scale-[0.98]"
              >
                See how it works <span aria-hidden="true" className="text-(--lp-accent)">▶</span>
              </a>
            </div>
          </div>
        </div>

        <div data-reveal className="lp-card lp-media lp-dither relative mt-12 border border-transparent p-3 sm:p-6">
          <div className="relative border border-white/20 p-4 sm:p-8">
            <HeroVisual />
          </div>
        </div>
      </section>

      {/* ── Demo: the product running, straight after the claim it makes ──
          Renders only when DEMO_YOUTUBE_URL is set. Placed here on purpose: the
          hero's primary CTA is "Watch demo", and a visitor who presses it should
          arrive in one scroll, before the argument starts. */}
      {demoVideoId && (
        <section id="demo" className="lp-band">
          <div className="lp-frame relative px-4 py-16 sm:px-6 sm:py-24">
            <Ticks />
            <Eyebrow>Demo</Eyebrow>
            <h2 className="mt-5 max-w-3xl text-[36px] sm:text-[48px]">
              The product, running.
            </h2>
            <p className="mt-5 max-w-xl text-[16px] leading-6 text-(--lp-muted)">
              One pass through Kairos: a document goes into the vault, a question comes back with
              its source, and a safety-critical question is refused rather than guessed.
            </p>
            <DemoPlayer videoId={demoVideoId} />
          </div>
        </section>
      )}

      {/* ── The problem: stated before any product claim ────────────────── */}
      <section id="problem" className="bg-(--lp-dark) text-white">
        <div className="lp-frame lp-frame--dark px-4 py-16 sm:px-6 sm:py-24">
          <div data-reveal>
            <Eyebrow>The problem</Eyebrow>
            <h2 className="mt-6 max-w-3xl text-[30px] sm:text-[44px]">
              This is not a filing problem.{" "}<br />
              <Box fill>It is a safety problem.</Box>
            </h2>
            <p className="mt-6 max-w-2xl text-[16px] leading-6 text-(--lp-dark-muted)">
              When a technician cannot find the right document in time, they work from memory. That
              is where incidents start.
            </p>
          </div>

          <div data-reveal className="mt-14 grid gap-px bg-(--lp-dark-line) sm:grid-cols-2 lg:grid-cols-4">
            {problemStats.map((stat) => (
              <div key={stat.figure} data-stagger className="bg-(--lp-dark) flex h-full flex-col p-5">
                <p className="lp-display text-[40px] leading-none text-(--lp-accent) sm:text-[48px]">{stat.figure}</p>
                <p className="mt-3 text-[14px] font-semibold text-white">{stat.label}</p>
                <p className="mb-5 mt-3 text-[13px] leading-5 text-(--lp-dark-muted)">{stat.body}</p>
                <a
                  href={stat.href}
                  target="_blank"
                  rel="noopener noreferrer"
                  /* min-h holds two lines, so a one-line source keeps its rule level with
                     the cards whose source wraps. */
                  className="mt-auto block min-h-11 border-t border-(--lp-dark-line) pt-3 text-[11px] leading-4 uppercase tracking-[0.08em] text-(--lp-dark-muted) transition-colors duration-150 hover:text-white"
                >
                  {/* The last word and the arrow never wrap apart, so a two-line source
                      does not leave the arrow alone on a line of its own. */}
                  {stat.source.slice(0, stat.source.lastIndexOf(" ") + 1)}
                  <span className="whitespace-nowrap">
                    {stat.source.slice(stat.source.lastIndexOf(" ") + 1)}
                    <Icon name="arrow-up-right" className="ml-1.5 inline-block size-3.5 align-[-3px] text-(--lp-accent)" />
                  </span>
                  <span className="sr-only">(opens in a new tab)</span>
                </a>
              </div>
            ))}
          </div>

          <p data-reveal className="mt-12 max-w-3xl text-[16px] leading-6 text-white">
            Search alone cannot fix this: nobody searches for a failure they have never heard
            of.{" "}
            <span className="text-(--lp-accent)">So Kairos does not wait to be asked.</span>
          </p>
        </div>
      </section>

      {/* ── How it works: one scenario, followed end to end ──────────────── */}
      <section id="how" className="border-t border-(--lp-line)">
        <div className="lp-frame relative px-4 py-16 sm:px-6 sm:py-24">
          <Ticks />
          <div data-reveal>
            <Eyebrow>How it works</Eyebrow>
            <h2 className="mt-6 max-w-3xl text-[30px] text-(--lp-ink) sm:text-[44px]">
              One pump, one work order,{" "}<br />
              <Box>start to finish.</Box>
            </h2>
            <p className="mt-6 max-w-xl text-[16px] leading-6 text-(--lp-muted)">
              Five steps, and nobody types a search.
            </p>
          </div>

          {/* A rail, not a mesh of cells. This content is ordered, and five equal
              boxes say "five categories" where a numbered rail says "five steps,
              in this direction". The last node is filled because the copy below
              turns on it. */}
          <ol data-reveal className="mt-12 grid gap-x-8 gap-y-10 sm:grid-cols-2 lg:grid-cols-5">
            {scenario.map((item, index) => {
              const last = index === scenario.length - 1;
              return (
                <li key={item.tag} data-stagger className="relative">
                  {!last && (
                    <span
                      aria-hidden="true"
                      className="absolute left-9 -right-4 top-4 hidden h-px bg-(--lp-line) lg:block"
                    />
                  )}
                  <div className="relative z-10 inline-flex items-center gap-3 bg-(--lp-bg) pr-3">
                    <span
                      className={`lp-display grid size-8 shrink-0 place-items-center rounded-full text-[15px] ${last ? "bg-(--lp-accent-strong) text-white" : "border border-(--lp-accent) bg-(--lp-bg) text-(--lp-accent-text)"}`}
                    >
                      {index + 1}
                    </span>
                    <span className="text-[11px] font-semibold uppercase tracking-[0.08em] text-(--lp-accent-text)">
                      {item.tag}
                    </span>
                  </div>
                  <h3 className="lp-display mt-4 text-[18px] leading-tight text-(--lp-ink)">{item.title}</h3>
                  <p className="mt-3 text-[14px] leading-5 text-(--lp-muted)">{item.body}</p>
                </li>
              );
            })}
          </ol>

          <p data-reveal className="mt-10 max-w-3xl text-[15px] leading-6 text-(--lp-muted)">
            That last step is the one people miss. A system that always answers is easy to build
            and impossible to trust in a plant.{" "}
            <strong className="font-semibold text-(--lp-ink)">Knowing when to stay quiet is the
              harder half, and it is why everything below exists.</strong>
          </p>
        </div>
      </section>

      {/* ── Capabilities: split layout with a composite media card ─────── */}
      <section id="capabilities" className="lp-band border-t border-(--lp-line)">
        <TabGroup>
        <div className="lp-frame relative px-4 py-16 sm:px-6 sm:py-24">
          <Ticks />
          <div className="grid gap-10 sm:gap-14 lg:grid-cols-[1fr_1.35fr]">
            <div data-reveal>
              <Eyebrow>Capabilities</Eyebrow>
              <h2 className="mt-6 text-[30px] text-(--lp-ink) sm:text-[44px]">
                Answers paired with{" "}<br />their <Box>evidence.</Box>
              </h2>
              <p className="mt-6 max-w-md text-[16px] leading-6 text-(--lp-muted)">
                Eight screens, one rule: nothing is claimed without a way to check it.
              </p>

              <div className="mt-10">
                {capabilities.map((item, index) => (
                    <TabButton
                      key={item.id}
                      index={index}
                      panelId="capability-panel"
                      className="relative block w-full border-b border-(--lp-line) py-4 pl-3 text-left"
                    >
                      {/* 20px / 500-on-active, matching the reference's own tab
                        metrics and its 0.24s colour easing. Light-section tokens:
                        this list sits on --lp-band, so --lp-accent-text and
                        --lp-tab-idle are the pair that clears 4.5:1 here. At 20px
                        these are not "large text", so --lp-accent (3.35:1) and the
                        dark-band tokens do not qualify. */}
                      <span className="lp-display text-[20px] text-(--lp-tab-idle) transition-colors duration-[240ms] ease-[cubic-bezier(0.4,0,0.2,1)] group-data-[on=false]:hover:font-medium group-data-[on=false]:hover:text-(--lp-ink) group-data-[on=true]:font-medium group-data-[on=true]:text-(--lp-accent-text)">
                        {item.name}
                      </span>
                      <span
                        aria-hidden="true"
                        className="absolute -bottom-px left-0 h-0.5 w-0 bg-(--lp-accent) transition-all duration-[240ms] ease-[cubic-bezier(0.4,0,0.2,1)] group-data-[on=true]:w-4/5"
                      />
                    </TabButton>
                ))}
              </div>
            </div>

            {/* Composite card: gradient media on top, white text block beneath. */}
            {/* Stretches to the tab list's full height rather than sitting short of
              it. The slack goes to the media panel, not the copy: a taller mock
              is the point of the card, a taller paragraph is just white space. */}
            <div id="capability-panel" data-reveal className="lp-card relative flex flex-col border border-(--lp-accent) bg-(--lp-surface)">
              <Ticks solid bottom />
              {capabilities.map((item, index) => (
              <TabPanel key={item.id} index={index} className="lp-swap flex flex-1 flex-col">
                {/* Both regions grow but neither shrinks (`flex: N 0 auto`), and the
                  slack is split 2:1 so a stretched card gives its extra height to
                  the mock rather than to the paragraph.

                  `flex-1` plus an explicit `min-h` is what clipped this panel
                  before: the card is a grid item stretched to the tab list's
                  height, so when a mock needed more room than that the flex line
                  was over-constrained, and an explicit `min-height` replaces the
                  automatic minimum size — so the panel shrank to its floor and cut
                  the last rows off Ingestion and Root cause. `shrink-0` restores
                  content as the floor and lets the card grow instead. */}
                <div className="lp-media lp-dither relative flex min-h-[340px] flex-[2_0_auto] flex-col p-5 sm:min-h-[350px] sm:p-6">
                  <p className="inline-block self-start bg-(--lp-accent-strong) px-3 py-1.5 text-[10px] font-semibold uppercase leading-4 tracking-[0.06em] text-white sm:text-[11px]">
                    {item.banner}
                  </p>
                  <div className="mt-5 flex flex-1 flex-col justify-center">
                    <item.Mock />
                  </div>
                </div>

                <div className="flex min-h-[208px] flex-[1_0_auto] flex-col justify-center p-5 sm:p-7">
                  <p className="text-[11px] font-semibold uppercase tracking-[0.1em] text-(--lp-accent-text)">{item.eyebrow}</p>
                  <h3 className="mt-3 text-[24px] text-(--lp-ink) sm:text-[32px]">{item.title}</h3>
                  <p className="mt-4 max-w-xl text-[15px] leading-6 text-(--lp-muted)">{item.body}</p>
                </div>
              </TabPanel>
              ))}
            </div>
          </div>
        </div>
              </TabGroup>
      </section>

      {/* ── System design: the capabilities layout, mirrored ─────────────── */}
      {/* Same split as Capabilities, a tab list beside a composite card whose
          media panel sits above its copy, but flipped so that the card is on the
          left and the heading, intro and tabs are right-aligned on the right.
          A dark section, so lp-frame--dark: without it the side rails render in
          the light hairline colour against black. */}
      <section id="system" className="bg-(--lp-dark) text-white">
        <TabGroup>
        <div className="lp-frame lp-frame--dark relative grid grid-cols-[minmax(0,1fr)] gap-10 px-4 py-16 sm:gap-14 sm:px-6 sm:py-24 lg:grid-cols-[1.35fr_1fr]">
          {/* The card is the diagram, nothing else. White edge to edge, padding
              included: these diagrams are drawn in a palette built for a white
              ground, and a white plate floating inside a dark panel framed them
              twice. The border is kept only so lp-card's hover can turn it accent. */}
          {/* From lg the white panel is taken out of flow (absolute inset-0), which
              is what keeps the card the same height as the tab list beside it. In
              flow, a tall diagram would drive the grid row and the card would run
              past the last tab; out of flow it contributes no height, so the row is
              sized by the tabs alone, and the card, being a grid item and so stretched
              by default, fills exactly that. The diagram then fits inside via
              max-h-full rather than setting the height itself.

              Below lg the columns stack, there is no sibling to match, and the panel
              goes back in flow on its own min-height. */}
          <div id="system-panel" data-reveal className="lp-card relative flex flex-col border border-(--lp-dark-line)">
            <Ticks solid bottom />
            {systemDesign.map((item, index) => (
              <TabPanel
                key={item.id}
                index={index}
                className="lp-swap flex min-h-[420px] flex-1 items-center justify-center overflow-x-auto bg-white p-4 sm:min-h-[520px] sm:p-6 lg:absolute lg:inset-0 lg:min-h-0"
              >
                <SystemDiagramImage src={item.src} alt={item.alt} />
              </TabPanel>
            ))}
          </div>

          {/* order-first below lg so the heading still introduces the card on a
              phone, rather than arriving underneath it. */}
          <div data-reveal className="order-first flex flex-col items-start text-left lg:order-last lg:items-end lg:text-right">
            <Eyebrow>System design</Eyebrow>
            <h2 className="mt-6 text-[30px] text-white sm:text-[44px]">
              Thirteen layers,{" "}<br />one <Box fill>path through.</Box>
            </h2>
            <p className="mt-6 max-w-md text-[16px] leading-6 text-(--lp-dark-muted)">
              A document goes in at one end and comes out as an answer someone can act on. The
              thirteen layers are grouped into the seven diagrams below; open one full size to read it.
            </p>

            <div className="mt-10 w-full">
              {systemDesign.map((item, index) => (
                  <TabButton
                    key={item.id}
                    index={index}
                    panelId="system-panel"
                    className="relative block w-full border-b border-(--lp-dark-line) py-4 pr-3 text-left lg:text-right"
                  >
                    {/* Mirror of the Capabilities tab, on dark tokens: at 20px
                        this is not "large text", but --lp-accent clears 4.5:1
                        against --lp-dark, so it qualifies here where it would
                        not on the light band. */}
                    <span className="lp-display text-[20px] text-(--lp-dark-muted) transition-colors duration-[240ms] ease-[cubic-bezier(0.4,0,0.2,1)] group-data-[on=false]:hover:font-medium group-data-[on=false]:hover:text-white group-data-[on=true]:font-medium group-data-[on=true]:text-(--lp-accent)">
                      {item.name}
                    </span>
                    <span
                      aria-hidden="true"
                      className="absolute -bottom-px left-0 h-0.5 w-0 bg-(--lp-accent) lg:left-auto lg:right-0 transition-all duration-[240ms] ease-[cubic-bezier(0.4,0,0.2,1)] group-data-[on=true]:w-4/5"
                    />
                  </TabButton>
              ))}
            </div>
          </div>
        </div>
              </TabGroup>
      </section>

      {/* ── Use cases: full-bleed tab bar over a media panel ───────────── */}
      <section id="field" className="border-t border-(--lp-line)">
        <TabGroup>
        <div className="lp-frame relative px-4 py-16 sm:px-6 sm:py-24">
          <Ticks />
          <div data-reveal>
            <Eyebrow>Use cases</Eyebrow>
            <h2 className="mt-6 text-[30px] text-(--lp-ink) sm:text-[44px]">
              Built for the <Box>way plants <span className="text-(--lp-accent)">actually run.</span></Box>
            </h2>
          </div>

          <div data-reveal className="mt-10">
            <div className="grid grid-cols-2 gap-px bg-(--lp-tab-line) sm:grid-cols-3 lg:grid-cols-6">
              {audiences.map((item, index) => (
                  <TabButton
                    key={item.name}
                    index={index}
                    panelId="audience-panel"
                    className="min-h-16 bg-(--lp-tab) px-4 py-5 text-center text-[15px] font-medium text-(--lp-ink) transition-colors data-[on=false]:hover:bg-(--lp-tab-hover) data-[on=true]:bg-(--lp-accent-strong) data-[on=true]:text-white"
                  >
                    {item.name}
                  </TabButton>
              ))}
            </div>

            <div id="audience-panel" className="lp-media lp-dither relative p-4 sm:p-8">
              {audiences.map((item, index) => (
              <TabPanel key={item.name} index={index} className="lp-swap">
                <div className="max-w-2xl">
                  <h3 className="text-[24px] text-white sm:text-[32px]">{item.title}</h3>
                  <p className="mt-3 text-[15px] leading-6 text-white/85">{item.body}</p>
                </div>
                <div className="mt-6 border border-white/20 p-2 sm:p-3">
                  <Shot src={item.shot} alt={`Kairos workspace: ${item.title.toLowerCase()}`} />
                </div>
              </TabPanel>
              ))}
            </div>
          </div>
        </div>
              </TabGroup>
      </section>

      {/* ── Evals: a real chart, on dark ───────────────────────────────── */}
      <section id="evidence" className="bg-(--lp-dark) text-white">
        <div className="lp-frame lp-frame--dark px-4 py-16 sm:px-6 sm:py-24">
          <div data-reveal>
            <Eyebrow>Evals</Eyebrow>
            <h2 className="mt-6 max-w-3xl text-[30px] sm:text-[44px]">
              No empty promises.{" "}<br />
              <Box fill>Provenance at 100%.</Box>
            </h2>
            <p className="mt-6 max-w-xl text-[16px] leading-6 text-(--lp-dark-muted)">
              Forty-six domain-expert questions, written against a fixed answer key, across fifteen
              categories. Higher is better.
            </p>
          </div>

          <div data-reveal className="mt-14">
            <p className="text-[11px] uppercase tracking-[0.12em] text-(--lp-dark-muted)">Graded outcomes, 46 questions</p>

            {/* pt-24 reserves room for the badge, value and sub-line stacked
                above each bar; a 100% bar would otherwise push them off. */}
            <div className="mt-6 flex gap-3 pt-24 sm:gap-5">
              {/* y axis every 10, labels centred on their gridline */}
              <div className="relative h-[460px] w-7 shrink-0" aria-hidden="true">
                {[100, 90, 80, 70, 60, 50, 40, 30, 20, 10, 0].map((n) => (
                  <span
                    key={n}
                    className="absolute right-0 translate-y-1/2 text-[11px] leading-none text-(--lp-dark-muted)"
                    style={{ bottom: `${n}%` }}
                  >
                    {n}
                  </span>
                ))}
              </div>

              <div className="relative min-w-0 flex-1">
                <div
                  aria-hidden="true"
                  className="absolute inset-0 border-b border-l border-(--lp-dark-line)"
                  style={{
                    backgroundImage: "linear-gradient(to top, var(--lp-dark-line) 1px, rgb(0 0 0 / 0) 1px)",
                    backgroundSize: "100% 10%",
                  }}
                />
                <ul className="relative grid h-[460px] grid-cols-3">
                  {evalBars.map((bar) => (
                    // Named for screen readers: the value and its label sat in separate lists, so a
                    // reader heard three numbers and then three names.
                    <li key={bar.label} className="relative" aria-label={`${bar.label}: ${bar.display}, ${bar.badge}, ${bar.sub}`}>
                      <div
                        className={`lp-bar absolute inset-x-[24%] bottom-0 ${bar.hero ? "lp-bar--hero lp-dither" : "bg-(--lp-bar-idle)"}`}
                        style={{ height: `${bar.value}%` }}
                      />

                      <div className="absolute inset-x-0 text-center" style={{ bottom: `calc(${bar.value}% + 14px)` }}>
                        <span className={`inline-block px-2 py-0.5 text-[10px] font-semibold tracking-[0.04em] ${bar.hero ? "bg-(--lp-accent-strong) text-white" : "text-(--lp-dark-muted)"}`}>
                          {bar.badge}
                        </span>
                        <p className={`lp-display mt-1.5 text-[26px] sm:text-[32px] ${bar.hero ? "text-white" : "text-(--lp-dark-muted)"}`}>
                          {bar.display}
                        </p>
                        <p className="mt-1 text-[11px] text-(--lp-dark-muted)">{bar.sub}</p>
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            </div>

            {/* x axis */}
            <div aria-hidden="true" className="ml-10 grid grid-cols-3 pt-4">
              {evalBars.map((bar) => (
                <div key={bar.label} className="text-center">
                  <p className={`text-[14px] font-semibold ${bar.hero ? "text-(--lp-accent)" : "text-white"}`}>{bar.label}</p>
                  <p className="mt-1 text-[12px] text-(--lp-dark-muted)">{bar.note}</p>
                </div>
              ))}
            </div>
            <p className="mt-8 max-w-2xl text-[13px] leading-5 text-(--lp-dark-muted)">
              One run, 18 October 2026, on Nemotron 3 Super with no fallback. The six refusals are
              correct: no authoritative source covers those questions.{" "}
              <a href="/docs/benchmarks" className="underline underline-offset-2 hover:text-white">
                What the four misses were
              </a>
            </p>
          </div>

          {/* The rest of the harness. Hairlines are drawn per cell rather than by a
              gap-px mesh over a tinted container: the suite count is data and does not
              divide evenly into two or three columns, and a mesh paints its container
              colour into whatever cells the last row leaves over, leaving a grey block
              where a card should be. Per-cell borders leave that space as section ground. */}
          <div data-reveal className="mt-16">
            <p className="text-[11px] uppercase tracking-[0.12em] text-(--lp-dark-muted)">The rest of the harness</p>
            <div className="mt-6 grid border-t border-l border-(--lp-dark-line) sm:grid-cols-2 lg:grid-cols-3">
              {evalSuites.map((suite) => (
                <div key={suite.name} data-stagger className="lp-cell lp-cell--dark border-b border-r border-(--lp-dark-line) bg-(--lp-dark) p-5">
                  <p className="text-[11px] uppercase tracking-[0.08em] text-(--lp-dark-muted)">{suite.name}</p>
                  <p className="lp-display mt-3 text-[32px] text-white">
                    {suite.headline}
                  </p>
                  <p className="mt-1 text-[12px] text-(--lp-accent)">{suite.headlineNote}</p>
                  <dl className="mt-4 space-y-1.5 border-t border-(--lp-dark-line) pt-3 text-[12px]">
                    {suite.rows.map(([term, value]) => (
                      <div key={term} className="flex justify-between gap-3">
                        <dt className="text-(--lp-dark-muted)">{term}</dt>
                        <dd className="text-right font-semibold text-white">{value}</dd>
                      </div>
                    ))}
                  </dl>
                </div>
              ))}

              {/* Ten suites into three columns leaves one card alone with two dead
                  cells beside it. This is one cell spanning both of them, so the last
                  row closes. It is filled rather than another stat card on purpose:
                  the grid states ten results, and the one thing none of them say is
                  how a result is decided, which is the claim the whole section rests on.

                  sm:col-span-2 covers lg too: at two columns it takes the last row,
                  at three it takes the two cells the tenth card leaves over. */}
              <div
                data-stagger
                className="border-b border-r border-(--lp-dark-line) bg-(--lp-accent-strong) p-5 sm:col-span-2"
              >
                <p className="text-[11px] uppercase tracking-[0.08em] text-white">How every one of these is graded</p>
                <p className="lp-display mt-3 text-[26px] leading-tight text-white sm:text-[30px]">
                  Fixed rules, never another model.
                </p>
                <p className="mt-3 max-w-2xl text-[13px] leading-5 text-white">
                  An answer must state the required facts, avoid the ruled-out ones and cite a source,
                  or it counts as wrong. Same rules every run, so the same answer always scores the same.
                </p>
              </div>
            </div>
          </div>


        </div>
      </section>

      {/* ── Provenance ──────────────────────────────────────────────────── */}
      <section id="provenance" className="lp-band border-t border-(--lp-line)">
        <div className="lp-frame relative px-4 py-16 sm:px-6 sm:py-24">
          <Ticks />
          <div data-reveal>
            <Eyebrow>Provenance</Eyebrow>
            <h2 className="mt-6 max-w-4xl text-[30px] text-(--lp-ink) sm:text-[44px]">
              No <Box>claim</Box> without its <Box fill>source.</Box>
            </h2>
            <p className="mt-6 max-w-xl text-[16px] leading-6 text-(--lp-muted)">
              Every fact carries six properties on its link, so you can check an answer, undo a
              replacement and tell a guess from a verified fact.
            </p>
          </div>

          {/* The live graph with the six properties attached under it: one illustrative
              fact, then its properties grouped as the three questions they answer. */}
          <div data-reveal className="mt-12 border border-(--lp-line) bg-(--lp-surface)">
            <div className="lp-media lp-dither relative p-3 sm:p-6">
              <div className="border border-white/20 p-2 sm:p-3">
                <Shot src="graph" alt="The Kairos knowledge graph: assets and facts joined by time-aware edges, each carrying its source and authority." />
              </div>
            </div>
            <div className="border-t border-(--lp-line) p-5">
              <p className="text-[11px] font-semibold uppercase tracking-[0.08em] text-(--lp-accent-text)">An example fact</p>
              <p className="lp-display mt-3 text-[18px] leading-tight text-(--lp-ink)">
                Feed pump EQ-101 takes seal part FSL-2240B, per Fischer bulletin FP-SB-2025-04.
              </p>
            </div>
            <div className="grid border-t border-(--lp-line) lg:grid-cols-3">
              {edgeGroups.map(({ tag, question, note, properties }) => (
                <div key={question} className="border-b border-(--lp-line) p-5 last:border-b-0 lg:border-b-0 lg:[&:not(:last-child)]:border-r">
                  <span className="text-[11px] font-semibold uppercase tracking-[0.08em] text-(--lp-accent-text)">{tag}</span>
                  <h3 className="lp-display mt-3 text-[18px] leading-tight text-(--lp-ink)">{question}</h3>
                  <p className="mt-3 text-[14px] leading-5 text-(--lp-muted)">{note}</p>
                  <dl className="mt-3 space-y-1">
                    {properties.map(([name, value]) => (
                      <div key={name} className="flex items-baseline gap-2">
                        <dt>
                          {/* <code>: literal property names on the edge, not prose. */}
                          <code className="text-[13px] font-semibold tracking-tight text-(--lp-accent-text)">{name}</code>
                        </dt>
                        <dd className="whitespace-nowrap text-[14px] leading-5 tabular-nums text-(--lp-ink)">{value}</dd>
                      </div>
                    ))}
                  </dl>
                </div>
              ))}
            </div>
          </div>
        </div>
      </section>
      {/* ── Tech stack: a tile grid of the real marks beside one claim ──── */}
      {/* The card sits centred on the textured backdrop with the same inset on every
          side; the copy is on the left and a 5 x 4 grid of the marks on the right. */}
      <section id="stack" className="border-t border-(--lp-line)">
        <div className="lp-frame px-4 py-8 sm:px-6 sm:py-12">
          <div className="lp-media lp-dither relative p-4 sm:p-10 lg:p-16">
            <div className="relative z-10 grid border border-(--lp-line) bg-(--lp-surface) lg:grid-cols-[1fr_auto]">
              <div className="flex flex-col items-start justify-center border-b border-(--lp-line) p-6 sm:p-10 lg:border-b-0 lg:px-14">
                <Eyebrow>Tech stack</Eyebrow>
                <h2 className="mt-6 text-[30px] text-(--lp-ink) sm:text-[40px]">
                  Built on tools{" "}<br />your IT{"\u00a0"}team <Box>already knows.</Box>
                </h2>
                <p className="mt-5 max-w-md text-[16px] leading-6 text-(--lp-muted)">
                  Standard, widely supported parts from the interface down to the models, so a
                  plant can host it, audit it and find people who know it.
                </p>
              </div>
              <div
                aria-hidden="true"
                className="grid grid-cols-5 gap-2 p-4 sm:gap-3 sm:p-10 lg:grid-cols-[repeat(5,88px)] lg:border-l lg:border-(--lp-line) lg:p-12 [&>*]:aspect-square"
              >
                {stackLayout.map((cell, i) =>
                  typeof cell === "number" ? (
                    <TechTile key={i} tech={techStack[cell]} />
                  ) : (
                    <div key={i} className="bg-(--lp-tab)" />
                  ),
                )}
              </div>
            </div>
          </div>
          <p className="sr-only">Built with {techStack.map((t) => t.name).join(", ")}.</p>
        </div>
      </section>
      {/* ── FAQ: two columns, category rail then the answers ──────────── */}
      <section id="faq" className="bg-(--lp-dark) text-white">
        <TabGroup>
        <div className="lp-frame lp-frame--dark px-4 py-16 sm:px-6 sm:py-24">
          <div data-reveal>
            <Eyebrow>FAQ</Eyebrow>
            <h2 className="mt-6 max-w-2xl text-[30px] sm:text-[44px]">
              Your questions,{" "}<br /><Box fill>answered.</Box>
            </h2>
            <p className="mt-6 max-w-md text-[15px] leading-6 text-(--lp-dark-muted)">
              The things people ask before they trust a system with a safety case. Still curious?
              Read the documentation, or open the workspace and try it yourself.
            </p>
            <a
              href="/docs"
              className="mt-6 inline-flex items-center gap-2.5 border border-(--lp-dark-line) px-4 py-2.5 text-[14px] text-white transition-colors duration-150 hover:border-(--lp-accent)"
            >
              Read documentation
              <span aria-hidden="true" className="text-(--lp-accent)">›</span>
            </a>
          </div>

          <div data-reveal className="mt-12 grid gap-10 lg:grid-cols-[0.8fr_1.4fr]">
            <div className="lp-dashed border-t">
              {faqGroups.map((group, index) => (
                  <TabButton
                    key={group.name}
                    index={index}
                    panelId="faq-answers"
                    className="lp-dashed flex w-full items-center justify-between border-b py-6 text-left"
                  >
                    <span className="lp-display text-[26px] text-(--lp-dark-muted) transition-colors sm:text-[32px] group-data-[on=false]:hover:text-white group-data-[on=true]:text-white">
                      {group.name}
                    </span>
                    <span aria-hidden="true" className="text-[18px] text-(--lp-dark-muted) transition-transform group-data-[on=true]:rotate-90 group-data-[on=true]:text-(--lp-accent)">›</span>
                  </TabButton>
              ))}
            </div>

            <div id="faq-answers" className="lp-dashed border-t">
              {faqGroups.map((group, index) => (
              <TabPanel key={group.name} index={index} className="lp-swap">
                {group.items.map(([question, answer], index) => (
                  <details key={question} className="lp-dashed group border-b" open={index === 0}>
                    <summary className="flex cursor-pointer list-none items-center justify-between gap-6 py-5 text-[17px] font-medium text-white marker:hidden hover:text-(--lp-accent)">
                      {question}
                      <span aria-hidden="true" className="shrink-0 text-[20px] text-(--lp-accent) transition-transform group-open:rotate-45">+</span>
                    </summary>
                    <p className="max-w-2xl pb-6 text-[15px] leading-6 text-(--lp-dark-muted)">{answer}</p>
                  </details>
                ))}
              </TabPanel>
              ))}
            </div>
          </div>
        </div>
              </TabGroup>
      </section>


      {/* ── Footer ──────────────────────────────────────────────────────── */}
      </main>

      <footer className="bg-(--lp-bg)">
        {/* At lg the vertical padding moves from the frame onto the columns, so the
            column dividers run the band's full height instead of stopping at the text. */}
        <div className="lp-frame px-4 py-14 sm:px-6 lg:py-0">
          <div className="grid gap-10 sm:grid-cols-2 lg:grid-cols-[2fr_repeat(3,0.6fr)]">
            <div className="lg:py-14">
              <div className="flex items-center gap-2.5">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src="/logo.png" alt="" width={26} height={26} className="object-cover" />
                <span className="lp-display text-[22px] text-(--lp-ink)">Kairos</span>
              </div>
              <p className="mt-4 max-w-xs text-[14px] leading-5 text-(--lp-muted)">
                The right knowledge to the right person at the moment of action.
              </p>
            </div>

            {footerColumns.map(({ heading, links }) => (
              <div key={heading} className="lg:border-l lg:border-(--lp-line) lg:py-14 lg:pl-8">
                <p className="lp-display text-[18px] text-(--lp-ink)">{heading}</p>
                <ul className="mt-4 space-y-2.5">
                  {links.map(([label, href]) => (
                    <li key={href}>
                      <a
                        href={href}
                        {...(href.startsWith("http") ? { target: "_blank", rel: "noreferrer noopener" } : {})}
                        className="text-[14px] text-(--lp-muted) transition-colors hover:text-(--lp-accent-text)"
                      >
                        {label}
                      </a>
                    </li>
                  ))}
                </ul>
              </div>
            ))}

          </div>
        </div>

        {/* Full-width divider — lives outside lp-frame so it runs edge-to-edge */}
        <div className="border-t border-(--lp-line)" />

        <div className="lp-frame px-4 pb-8 pt-6 sm:px-6">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <p className="text-[12px] uppercase tracking-[0.08em] text-(--lp-muted)">
              © 2026 Kairos
            </p>
            <div className="flex items-center gap-2">
              <a
                href={GITHUB_URL}
                target="_blank"
                rel="noreferrer noopener"
                aria-label="Kairos on GitHub"
                className="grid size-9 place-items-center bg-(--lp-ink) text-white transition-colors hover:bg-(--lp-accent-strong)"
              >
                <GithubIcon />
              </a>
              {/* The YouTube mark only when the video is on YouTube; it pointed at a Drive file. */}
              {demoVideoId && (
                <a
                  href={`https://www.youtube.com/watch?v=${demoVideoId}`}
                  target="_blank"
                  rel="noreferrer noopener"
                  aria-label="Watch the Kairos demo"
                  className="grid size-9 place-items-center bg-(--lp-ink) text-white transition-colors hover:bg-(--lp-accent-strong)"
                >
                  <YoutubeIcon />
                </a>
              )}
            </div>
          </div>
        </div>
      </footer>
    </div>
  );
}
