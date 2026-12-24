// Graph context panels: the key to the canvas, and every relationship on it in words.
import { AuthorityBadge, DataTable, StatusBadge, type TableColumn } from "@/components/ui";
import { Icon } from "@/components/icon";
import { GRAPH_KINDS, relationshipLabel, utcDay } from "@/components/knowledge-graph";
import { label } from "@/lib/labels";
import type { AuthorityLevel, GraphEdgeData, KnowledgeGraphData } from "@/lib/types";

// What a line says, matching `edgeStyle` in knowledge-graph.tsx: colour is the source's authority,
// the dash is the verification state, and grey is a position or an event rather than a fact.
const LINE_ITEMS = [
  { color: "var(--verified)", label: "L1–L2 source" },
  { color: "var(--info)", label: "L3 source" },
  { color: "var(--caution)", label: "L4–L5 source" },
  { color: "var(--danger)", label: "Disputed" },
  { color: "var(--muted)", label: "Not yet verified", dash: "dashed" },
  { color: "var(--muted)", label: "Superseded", dash: "dotted", faint: true },
  { color: "var(--muted)", label: "Position or event", faint: true },
] satisfies { color: string; label: string; dash?: "dashed" | "dotted"; faint?: boolean }[];

export function GraphLegend() {
  return (
    <div className="grid gap-3 text-label text-muted">
      <div className="grid grid-cols-2 gap-x-3 gap-y-1.5 border-b border-line pb-3 sm:grid-cols-4 2xl:grid-cols-2">
        {GRAPH_KINDS.map(({ kind, icon }) => (
          <span key={kind} className={kind === "Asset" ? "flex items-center gap-1.5 text-accent" : "flex items-center gap-1.5"}>
            <Icon name={icon} size={14} />
            {kind}
          </span>
        ))}
      </div>
      <p>A line&apos;s colour is the authority of the source behind the fact; a dashed line, in any colour, is not yet verified.</p>
      <div className="grid grid-cols-2 gap-x-3 gap-y-1.5 sm:grid-cols-4 2xl:grid-cols-2">
        {LINE_ITEMS.map(({ color, label: text, dash, faint }) => (
          <span key={text} className="flex items-center gap-1.5">
            <span
              className={dash ? "inline-block w-6 border-t-2" : "inline-block h-0.5 w-6"}
              style={dash ? { borderColor: color, borderStyle: dash, opacity: faint ? 0.5 : 1 } : { backgroundColor: color, opacity: faint ? 0.6 : 1 }}
            />
            {text}
          </span>
        ))}
      </div>
    </div>
  );
}

type RelationshipRow = { edge: GraphEdgeData; from: string; to: string } & Record<string, unknown>;

const VERIF_TONE = { verified: "verified", unverified: "caution", disputed: "danger", superseded: "neutral" } as const;

/** Every relationship on the canvas as a table: the text alternative to the drawing. */
export function RelationshipList({ graph }: { graph: KnowledgeGraphData }) {
  const name = (id: string) => graph.nodes.find((n) => n.id === id)?.label ?? id;
  const rows: RelationshipRow[] = graph.edges.map((edge) => ({ edge, from: name(edge.source), to: name(edge.target) }));
  const columns: TableColumn<RelationshipRow>[] = [
    { key: "from", label: "From", sortValue: (r) => r.from, render: (r) => <span className="break-words">{r.from}</span> },
    { key: "relationship", label: "Relationship", sortValue: (r) => r.edge.label, render: (r) => relationshipLabel(r.edge.label) },
    { key: "to", label: "To", className: "w-[24%]", sortValue: (r) => r.to, render: (r) => <span className="break-words">{r.to}</span> },
    {
      key: "authority",
      label: "Authority",
      sortValue: (r) => r.edge.authority_level ?? 9,
      render: (r) => r.edge.structural ? <span className="text-muted">Not a fact</span> : <AuthorityBadge level={r.edge.authority_level as AuthorityLevel} />,
    },
    {
      key: "verification",
      label: "Verification",
      sortValue: (r) => r.edge.verification_status ?? "",
      render: (r) => r.edge.structural ? null : <StatusBadge tone={VERIF_TONE[r.edge.verification_status]}>{label(r.edge.verification_status)}</StatusBadge>,
    },
    {
      key: "valid",
      label: "Valid",
      className: "w-[19%]",
      sortValue: (r) => r.edge.valid_from ?? "",
      render: (r) => r.edge.structural ? null : (
        // Each date stays whole, but the range may wrap: on one line it ran past the fixed-width cell ("to n").
        <span className="tabular">
          <span className="whitespace-nowrap">{utcDay(r.edge.valid_from)}</span> to{" "}
          <span className="whitespace-nowrap">{r.edge.valid_to.startsWith("9999") ? "now" : utcDay(r.edge.valid_to)}</span>
        </span>
      ),
    },
  ];
  return <DataTable<RelationshipRow> columns={columns} rows={rows} keyFn={(r) => r.edge.id} pageSize={10} minWidth={780} />;
}
