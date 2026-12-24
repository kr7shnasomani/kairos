/**
 * What the landing page's system map says, and when each piece of it moves.
 * Every sentence is a claim about the code: change the code, change the line here.
 * `system-map.test.tsx` ties the numbers to the backend.
 */

/** One column of a part's inner steps: a single step, or the branches it splits into. */
type Column = string | string[];

type Part = {
  name: string;
  sub?: string;
  /** Left edge, vertical centre, width and height, in the map's own units. */
  box: [x: number, y: number, w: number, h: number];
  does: string;
  built: string;
  safe: string;
  steps: Column[];
};

export const VIEW = { w: 1304, h: 510 } as const;

const A = 290;
const B = 490;
const MEM = 732;
const D = 922;
const E = 1114;
const row = (n: number) => 84 + n * 56;
const main = (x: number, n: number): Part["box"] => [x, row(n), 150, 44];
const cell = (n: number): Part["box"] => [MEM, 84 + n * (280 / 3), 134, 44];

export const parts = {
  door: {
    name: "Access check", box: [228, 282, 28, 452],
    does: "Checks who you are, your role and your plant site before anything is read.",
    built: "Amazon Cognito for sign-in, Open Policy Agent for the rules.",
    safe: "If the rules cannot be checked, the answer is no.",
    steps: ["Read the sign-in", "Verify with Cognito", "Find role and site", "Ask the rules", ["Allow", "Refuse"]],
  },
  api: {
    name: "API service", sub: "FastAPI", box: main(A, 0),
    does: "Takes questions and page requests and passes each to the right service.",
    built: "FastAPI, with a Next.js web app that also installs on phones.",
    safe: "Your plant site comes from your sign-in, never from the request.",
    steps: ["Start a trace", "Limit the rate", "Keep to your site", ["Search", "Assets", "Documents", "Compliance", "Governance"]],
  },
  evt: {
    name: "Event processing", sub: "Celery, Redis", box: main(A, 2),
    does: "Turns eight kinds of plant event into one format and starts the right work.",
    built: "A Go connector for plant systems, with Celery and Redis for the queue.",
    safe: "An event counts as seen only after it is saved, so a failed one can be sent again.",
    steps: [["Work order", "Permit", "Alarm", "Shift handover", "Four other kinds"], "Seen before?", "Save the event", "Link related events", ["Permit: at once", "Job: wait 5 min"]],
  },
  read: {
    name: "Reading", sub: "Text, scan, voice", box: main(A, 5),
    does: "Reads documents, scans, engineering drawings and voice notes, each in its own way.",
    built: "NVIDIA Nemotron for scans and drawings, Groq Whisper for speech.",
    safe: "Drawings and voice notes always go to a person before they count as fact.",
    steps: ["Keep the original", "What kind of file?", ["Text, sheet, email", "Scan: OCR model", "Drawing: vision AI", "Voice: speech AI"], "Score the reading", ["Clear: carry on", "Unclear: a person"]],
  },
  fact: {
    name: "Fact extraction", sub: "AI and rules", box: main(B, 5),
    does: "Finds facts in the text and matches them to real equipment.",
    built: "An NVIDIA Nemotron model, with simple rules as backup.",
    safe: "Too many human corrections pause it for that type of equipment.",
    steps: ["Split the text", "AI finds facts", "Score each fact", "Match to real assets", ["0.7 or more: graph", "Below: quarantine", "Unknown tag: ask"]],
  },
  idx: {
    name: "Search indexes", sub: "Word and meaning", box: cell(0),
    does: "Makes every document findable by its exact words and by its meaning.",
    built: "Elasticsearch for words, Qdrant and Jina for meaning.",
    safe: "If one search is down, the other still brings back results.",
    steps: ["Document text", ["Index the words", "Split into chunks"], ["Elasticsearch", "Turn into numbers"], ["Exact tags, clauses", "Qdrant: meaning"]],
  },
  neo: {
    name: "Knowledge graph", sub: "Neo4j", box: cell(1),
    does: "Links equipment, documents, events and people over time.",
    built: "Neo4j, with six kinds of item and time-stamped links.",
    safe: "Facts are never erased. The old link is closed with an end date.",
    steps: ["New fact", ["Valid from, to", "Trust level", "Source document", "Confidence", "Review status"], "One link per fact", "Close the old one"],
  },
  aur: {
    name: "Records", sub: "Aurora DSQL", box: cell(2),
    does: "Keeps the day-to-day records of the plant and of every decision.",
    built: "Amazon Aurora DSQL.",
    safe: "A repeated event with different content is rejected, never written over.",
    steps: [["Events", "Briefs", "Reviews", "Change requests", "Audit trail"], "Already saved?", ["New: save it", "Same: skip it", "Different: reject"]],
  },
  s3: {
    name: "File vault", sub: "Amazon S3", box: cell(3),
    does: "Keeps every original file exactly as it arrived.",
    built: "Amazon S3, with a SHA-256 fingerprint for each file.",
    safe: "Files are never changed or deleted.",
    steps: ["Check the file", "Take a fingerprint", "Already stored?", "Store, no overwrite", "New one closes old"],
  },
  quar: {
    name: "Quarantine", sub: "Unverified facts", box: [724, 438, 150, 44],
    does: "Holds anything Kairos is not sure about, clearly marked as unverified.",
    built: "Aurora DSQL, with a confidence limit of 0.7.",
    safe: "Nothing leaves by itself. Only a person can approve it.",
    steps: [["Weak facts", "Voice notes", "Interview answers", "Exit interviews", "Site deviations"], "Mark unverified", "Set a deadline", ["Approve", "Dispute", "Ask for more"]],
  },
  ret: {
    name: "Retrieval", sub: "Ranked by trust", box: main(D, 0),
    does: "Runs both searches together, then puts the most trusted sources first.",
    built: "Rank fusion, plus a trust level stored with every document.",
    safe: "A replaced document is not used as evidence, unless you ask about the past.",
    steps: ["Expand plant names", ["Search by word", "Search by meaning"], "Drop old versions", "Merge and rank", "Trusted first"],
  },
  gate: {
    name: "Safety gate", sub: "Answer or refuse", box: main(E, 0),
    does: "Checks the evidence before the AI writes, then checks the answer after.",
    built: "Fixed rules, not an AI model, so it behaves the same every time.",
    safe: "Only evidence about the same equipment counts for a safety answer.",
    steps: ["A safety question?", "Check the evidence", "AI writes", "Check the answer", ["Answer, with sources", "Refuse, with sources"]],
  },
  rca: {
    name: "Root cause", sub: "AI investigation", box: main(D, 1),
    does: "Investigates like an engineer: it picks what to look up next, then tests each cause.",
    built: "An AI agent with six lookup tools and a 90-day timeline.",
    safe: "It can only look at the asset you asked about, equipment like it, and what your role may see.",
    steps: ["90-day timeline", "Plan next lookup", ["Failure history", "Similar equipment", "Pending changes", "Document search", "Graph, field notes"], "Write the causes", "Test each source", "Drop weak causes"],
  },
  llm: {
    name: "AI models", sub: "With backups", box: main(E, 1),
    does: "Writes answers and causes only from the evidence it is given.",
    built: "Nemotron 3 Super on Nebius Token Factory, then the backups that are set up.",
    safe: "A backup model's answer goes through the same safety gate.",
    steps: ["Nebius", "NVIDIA NIM", "OpenRouter", "Gemini", "Ollama"],
  },
  brf: {
    name: "Brief engine", sub: "No AI model", box: main(D, 2),
    does: "Gathers everything known about the job in one go and writes a short brief.",
    built: "Plain code reading the graph, both searches and the records.",
    safe: "If one lookup fails, the brief still goes out and says what was not checked.",
    steps: ["Job details", ["Known facts", "Similar cases", "Procedures", "Open conflicts", "Unverified notes"], "Attach the sources", "Pick the headline", "List the actions"],
  },
  del: {
    name: "Delivery", sub: "Phone and desktop", box: main(E, 2),
    does: "Decides who gets the brief and when, then waits for them to confirm it.",
    built: "The Next.js web app, on a phone or a desktop.",
    safe: "At most six an hour for each person. Critical and permit briefs skip the limit, and a permit needs two signatures.",
    steps: ["Who needs it?", "Plant shut down?", "Under six an hour?", ["Send now", "Hold, and show why"], "Reader confirms"],
  },
  comp: {
    name: "Compliance", sub: "Clause by clause", box: main(D, 3),
    does: "Checks every clause against every asset it applies to.",
    built: "Neo4j graph queries. No AI model.",
    safe: "Each gap names one clause and one asset, so it can be checked by hand.",
    steps: ["Load the clauses", "Match to assets", "Find the document", ["Covered", "Not verified yet", "Missing: a gap"]],
  },
  pack: {
    name: "Audit pack", sub: "Evidence ready", box: main(E, 3),
    does: "Collects the evidence for each clause into one pack for the auditor.",
    built: "The same graph evidence, with the original file names.",
    safe: "A person always signs. Kairos prepares the audit, it does not pass it.",
    steps: ["Pick a framework", "Collect evidence", "Name every file", "All of it verified?", ["Ready to sign", "Needs a person"]],
  },
  hist: {
    name: "Asset history", sub: "What was true when", box: main(D, 4),
    does: "Shows what was known about an asset on any date.",
    built: "Time-stamped links in Neo4j.",
    safe: "A date in the past never shows facts that came later.",
    steps: ["Pick a date", "Read the asset", "Keep what was true", "Trusted first", ["Documents", "Facts", "Drawing links"]],
  },
  imp: {
    name: "Change impact", sub: "What it affects", box: main(E, 4),
    does: "Shows everything that rests on a document before you replace it.",
    built: "Neo4j graph queries from the document outward.",
    safe: "Replacing a trusted document needs an approved change request.",
    steps: ["Changed document", "Find its facts", ["Assets affected", "Other links"], "Count the impact", "Ask for review"],
  },
  conf: {
    name: "Conflict check", sub: "Sources disagree", box: main(D, 5),
    does: "Spots two sources that disagree and sends each case down the right path.",
    built: "Neo4j graph queries, with an AI draft of the change.",
    safe: "The draft can only cite the sources in the conflict. It never edits a document.",
    steps: ["New claim arrives", "Same asset, topic?", "Another source?", ["Small: 5 days", "Safety value: 24 h"], ["Fix the record", "Draft the change"]],
  },
  app: {
    name: "Human approval", sub: "Final decision", box: main(E, 5),
    does: "People with the right role approve facts and changes. Kairos cannot do this itself.",
    built: "Review pages with roles, or a signed message from the plant's own system.",
    safe: "The person who asked for a change cannot approve it. Late reviews are passed up.",
    steps: ["Has the right role?", "Not the requester?", ["Approve", "Reject"], "Close the old value", "Settle the conflict", "Record who and why"],
  },
  aud: {
    name: "Audit log", box: [380, 493, 278, 30],
    does: "Keeps a record of what was asked, decided and changed.",
    built: "Aurora DSQL.",
    safe: "The sources used are stored with each answer.",
    steps: ["Something happens", ["Who", "What", "When", "Sources used"], "Store the record", "Show on Audit page"],
  },
  job: {
    name: "Background jobs", box: [683, 493, 278, 30],
    does: "Runs the long work, so people never wait on it.",
    built: "Temporal for documents and interviews, Celery with six queues for the rest.",
    safe: "A document that fails halfway continues from the step that failed.",
    steps: ["Work arrives", ["Temporal", "Celery"], "Run the step", "Failed? Try again", "Resume, not restart"],
  },
  mon: {
    name: "Monitoring", box: [986, 493, 278, 30],
    does: "Follows each request through every service and tracks AI quality.",
    built: "OpenTelemetry with Grafana Cloud, and Amazon CloudWatch for logs.",
    safe: "New AI models are tested against known answers. The test reports only, for now.",
    steps: ["Every request", ["Traces", "Metrics"], "Grafana Cloud", ["Slow or failing step", "AI quality"]],
  },
} satisfies Record<string, Part>;

export type PartKey = keyof typeof parts;
export const partKeys = Object.keys(parts) as PartKey[];
export const partOf = (key: PartKey): Part => parts[key];

/** Never dark: these run behind every feature. */
export const ALWAYS_ON: readonly PartKey[] = ["aud", "job", "mon"];
/** Where Kairos stops and a person or a rule decides, so they light in the accent. */
export const STOPS: readonly PartKey[] = ["quar", "gate", "app"];
/** The confidence check sits on the wire from Fact extraction to memory. */
export const CHECK = { x: 682, y: 364 } as const;

const RETURN = "H1288V18H104V38";
export const lines = {
  p1: "M208 84H228", p2: "M208 196H228", p3: "M208 364H228",
  a1: "M256 84H290", a2: "M440 84H724",
  e1: "M256 196H290", e2: "M440 196H724",
  d1: "M256 364H290", d2: "M440 364H490", d3: "M640 364H724", d4: "M640 364H682V438H724",
  r1: "M874 84H922", r2: "M1072 84H1114", g1: "M1174 106V118", g2: "M1204 118V106", g3: `M1264 84${RETURN}`,
  c1: "M874 140H922", c2: "M1072 140H1114",
  b1: "M874 196H922", b2: "M1072 196H1114", b3: `M1264 196${RETURN}`,
  n1: "M874 252H922", n2: "M1072 252H1114", n3: `M1264 252${RETURN}`,
  t1: "M874 308H922", t2: "M1072 308H1114", t3: `M1264 308${RETURN}`,
  f1: "M874 364H922", f2: "M1072 364H1114",
  q1: "M874 438H1206V386", h1: "M1172 386V400H874",
} as const;

export type LineKey = keyof typeof lines;
type Token = PartKey | LineKey | "check";

type Feature = {
  name: string;
  who: string;
  ask: string;
  result: string;
  note: string;
  /** The part to rest on once the result is in. */
  key: PartKey;
  /** In order: a line draws, then what it reaches lights. Parts in one group light together. */
  path: Token[][];
};

/** The same eight features as Capabilities, in the same order. `\u2060` keeps a tag on one line. */
export const features: Feature[] = [
  {
    name: "Briefs", key: "brf", who: "Plant maintenance system",
    ask: "Work order opened: seal failure on pump P-\u20601101A.",
    result: "Brief sent to the technician.", note: "Four seal failures in 84 days, with the sources for each.",
    path: [["p2", "door", "e1", "evt"], ["e2", "neo", "idx", "aur"], ["b1", "brf"], ["b2", "del"], ["b3"]],
  },
  {
    name: "Expert copilot", key: "gate", who: "Engineer, asking a question",
    ask: "What is the minimum flow for pump P-\u20601101A?",
    result: "150 m³/h, with its sources.", note: "If the evidence were weak, it would refuse and show the documents.",
    path: [["p1", "door", "a1", "api"], ["a2", "idx"], ["r1", "ret"], ["r2", "gate"], ["g1", "llm"], ["g2"], ["g3"]],
  },
  {
    name: "Root cause", key: "rca", who: "Reliability engineer",
    ask: "Why does pump P-\u20601101A keep failing?",
    result: "Likely causes, ranked by evidence.", note: "Causes that their sources do not support are dropped.",
    path: [["p1", "door", "a1", "api"], ["a2", "neo", "aur", "idx"], ["c1", "rca"], ["c2", "llm"], ["g2", "gate"], ["g3"]],
  },
  {
    name: "Compliance", key: "comp", who: "Compliance officer",
    ask: "Are we ready for the next audit?",
    result: "Gaps listed, audit pack ready.", note: "Each gap names one clause and one asset.",
    path: [["p1", "door", "a1", "api"], ["a2", "neo"], ["n1", "comp"], ["n2", "pack"], ["n3"]],
  },
  {
    name: "Ingestion", key: "read", who: "Engineer, uploading a file",
    ask: "The maker's new bulletin for pump P-\u20601101A.",
    result: "Filed and ready to search.", note: "Facts Kairos is unsure of wait for a person.",
    path: [["p3", "door", "d1", "read"], ["d2", "fact"], ["d3", "check", "neo"], ["idx", "aur", "s3"], ["d4", "quar"]],
  },
  {
    name: "Assets", key: "hist", who: "Engineer, on the pump's page",
    ask: "What was known three months ago, and what rests on it?",
    result: "The history, and everything affected.", note: "Old values stay, with the dates they were true.",
    path: [["p1", "door", "a1", "api"], ["a2", "neo"], ["t1", "hist"], ["t2", "imp"], ["t3"]],
  },
  {
    name: "Governance", key: "conf", who: "Kairos, after the new bulletin",
    ask: "The bulletin says 150 m³/h. The procedure says 120.",
    result: "Change approved by an engineer.", note: "The old value is closed, not deleted.",
    path: [["neo"], ["f1", "conf"], ["f2", "app"], ["h1", "aur"]],
  },
  {
    name: "Field capture", key: "quar", who: "Technician, voice note",
    ask: "That control valve sticks on small moves.",
    result: "Approved, and now part of memory.", note: "Until then it was clearly marked as unverified.",
    path: [["p3", "door", "d1", "read"], ["d2", "fact"], ["d4", "check", "quar"], ["q1", "app"], ["h1"]],
  },
];

const SPEED = 0.35; // map units per millisecond
const DWELL = 2400; // how long a part stays open before the path moves on
const REST = 5000; // how long the result stays before the next feature

/** Length of a path made only of M, H and V, which is all the map draws. */
export function lineLength(d: string): number {
  let [x, y, total] = [0, 0, 0];
  for (const [, cmd, a, b] of d.matchAll(/([MHV])(\d+)(?: (\d+))?/g)) {
    if (cmd === "M") [x, y] = [Number(a), Number(b)];
    else if (cmd === "H") { total += Math.abs(Number(a) - x); x = Number(a); }
    else { total += Math.abs(Number(a) - y); y = Number(a); }
  }
  return total;
}

type Timeline = {
  lines: { key: LineKey; from: number; to: number }[];
  /** When each part, or the check, lights. */
  lit: { key: PartKey | "check"; at: number }[];
  /** The parts that open below the map, in order. */
  stops: { key: PartKey; at: number }[];
  /** The path is complete and the result is in. */
  end: number;
  total: number;
};

/** One clock per feature: a line draws at a steady speed, and a part lights when the line before it arrives. */
export function timeline(feature: Feature): Timeline {
  const out: Timeline = { lines: [], lit: [], stops: [], end: 0, total: 0 };
  let t = 0;
  for (const group of feature.path) {
    let opened = false;
    for (const token of group) {
      if (token in lines) {
        const key = token as LineKey;
        const to = t + Math.min(2200, Math.max(260, lineLength(lines[key]) / SPEED));
        out.lines.push({ key, from: t, to });
        t = to;
      } else if (token === "check") {
        // Partway along the line just drawn, which has already passed it.
        out.lit.push({ key: token, at: out.lines.at(-1)!.from + (CHECK.x - 640) / SPEED });
      } else {
        const key = token as PartKey;
        out.lit.push({ key, at: t });
        if (key !== "door" && !opened) {
          opened = true;
          out.stops.push({ key, at: t });
        }
      }
    }
    if (opened) t += DWELL;
  }
  return { ...out, end: t, total: t + REST };
}
