import { SourceChip, StatusBadge } from "@/components/ui";
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui-card";
import { ViewFileLink } from "@/components/view-file-link";
import type { RcaOperatingConditions, SensorSummary } from "@/lib/types";

const SHIFT: Record<string, { tone: "caution" | "neutral"; text: string }> = {
  above: { tone: "caution", text: "Above its normal range" },
  below: { tone: "caution", text: "Below its normal range" },
  within: { tone: "neutral", text: "Within its normal range" },
};

const day = (iso: string) =>
  new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

const at = (iso: string) =>
  `${new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "UTC" })} UTC`;

function Period({ label, stats, unanswered }: { label: string; stats: SensorSummary | null; unanswered: boolean }) {
  return (
    <div className="min-w-0">
      <dt className="text-label font-semibold text-muted">{label}</dt>
      {stats ? (
        <dd className="mt-0.5 text-caption text-muted">
          <span className="tabular block text-body font-semibold text-ink">Average {stats.mean}</span>
          <span className="tabular block">Lowest {stats.min}, highest {stats.max}</span>
          <span className="block">
            {stats.count} readings{stats.first && stats.last ? `, ${at(stats.first)} to ${at(stats.last)}` : ""}
          </span>
        </dd>
      ) : (
        <dd className="mt-0.5 text-caption text-muted">{unanswered ? "The historian did not answer" : "No readings"}</dd>
      )}
    </div>
  );
}

/** Why there is nothing to compare, in the words of the page. */
function emptyReason(c: RcaOperatingConditions): string {
  if (c.status === "unavailable") return "The plant data connector did not answer in time, so this analysis has no sensor readings.";
  return c.unverified_topology_present
    ? "A drawing names sensors for this asset, but no engineer has verified them yet, so they are not used."
    : "No verified drawing shows a sensor on this asset, so there are no readings to compare.";
}

/** What the asset's verified sensors read before the failure, against an earlier normal period. */
export function OperatingConditionsCard({ conditions }: { conditions: RcaOperatingConditions | null | undefined }) {
  if (!conditions) return null;
  const { status, tags } = conditions;
  const simulated = status === "simulated";
  return (
    <Card className="overflow-hidden shadow-sm">
      <CardHeader className="border-b border-line p-4 sm:px-5">
        <div className="flex flex-wrap items-center gap-2">
          <CardTitle className="text-sm">Operating conditions</CardTitle>
          {simulated && <StatusBadge tone="caution">Simulated</StatusBadge>}
        </div>
        <CardDescription>
          Sensor readings from {day(conditions.before.from)} until the incident date, against a normal period
          from {day(conditions.normal.from)} to {day(conditions.normal.to)}.
        </CardDescription>
      </CardHeader>
      {tags.length === 0 ? (
        <p className="p-4 text-caption text-muted sm:px-5">{emptyReason(conditions)}</p>
      ) : (
        <>
          {simulated && (
            <p className="border-b border-line p-4 text-caption text-ink sm:px-5">
              These numbers are made up, because no plant historian is connected. They were not used in the analysis.
            </p>
          )}
          <ul className="divide-y divide-line">
            {tags.map((t) => (
              <li key={t.tag} className="p-4 sm:px-5">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="tabular text-body font-semibold text-ink [overflow-wrap:anywhere]">{t.tag}</span>
                  {t.shift && <StatusBadge tone={SHIFT[t.shift].tone}>{SHIFT[t.shift].text}</StatusBadge>}
                </div>
                <dl className="mt-2 grid gap-3 sm:grid-cols-2">
                  <Period label="Before the failure" stats={t.before} unanswered={t.unanswered.includes("before")} />
                  <Period label="Normal period" stats={t.normal} unanswered={t.unanswered.includes("normal")} />
                </dl>
              </li>
            ))}
          </ul>
          <div className="flex flex-wrap items-center gap-2 border-t border-line p-4 text-caption text-muted sm:px-5">
            <span>
              {simulated ? "Simulated readings" : "Read from the plant historian, in each sensor's own unit"}
              {conditions.tags_not_read > 0 && `, ${conditions.tags_not_read} more ${conditions.tags_not_read === 1 ? "sensor" : "sensors"} not read`}.
              {" "}A sensor on the drawing can belong to other equipment there. Verified drawing
            </span>
            {conditions.source_documents.map((id) => (
              <span key={id} className="inline-flex items-center gap-2">
                <SourceChip>{id}</SourceChip>
                <ViewFileLink documentId={id} accessibleName={`Open drawing ${id}`} />
              </span>
            ))}
          </div>
        </>
      )}
    </Card>
  );
}
