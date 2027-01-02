import { Fragment } from "react";
import { RouteLink } from "@/components/route-link";
import { label } from "@/lib/labels";
import type { OldValue } from "@/lib/types";

/** Says that this document still gives a value a later source replaces. `items` is null when nobody could look. */
export function OldValuesNotice({ items }: { items: OldValue[] | null }) {
  if (!items) {
    return (
      <p data-testid="old-values-unchecked" className="mt-4 rounded-xl border border-line bg-surface p-4 text-caption text-muted">
        Couldn&apos;t check whether this document still gives a value that has been replaced.
      </p>
    );
  }
  // One procedure can cover several items of equipment, each with a conflict of its own about the same value.
  const groups = new Map<string, OldValue[]>();
  for (const v of items) {
    const key = [v.parameter, v.old_value, v.new_value, v.decided, v.refused].join("|");
    groups.set(key, [...(groups.get(key) ?? []), v]);
  }
  if (!groups.size) return null;
  return (
    <div data-testid="old-values" role="status" className="mt-4 rounded-xl border border-[color-mix(in_srgb,var(--caution)_35%,var(--line))] bg-[color-mix(in_srgb,var(--caution)_9%,var(--surface))] p-4">
      <p className="text-body font-semibold text-caution">Needs review</p>
      <ul className="mt-1 space-y-2">
        {[...groups.entries()].map(([key, group]) => {
          const [v] = group;
          return (
            <li key={key} className="text-caption">
              <p>
                {label(v.parameter)} <span className="tabular font-semibold">{v.old_value}</span> {v.refused ? "was marked as wrong by a reviewer" : <>{v.decided ? "was replaced by" : "may be replaced by"} <span className="tabular font-semibold">{v.new_value}</span></>} on{" "}
                {group.map((g, i) => (
                  <Fragment key={g.asset_id}>
                    {i > 0 && (i === group.length - 1 ? " and " : ", ")}
                    <RouteLink href={g.conflict_id ? `/governance/conflicts/${encodeURIComponent(g.conflict_id)}` : `/assets/${encodeURIComponent(g.asset_id)}`} className="tabular font-semibold text-link hover:underline" fallback={<span className="tabular font-semibold">{g.asset_id}</span>}>
                      {g.asset_id}
                    </RouteLink>
                  </Fragment>
                ))}
                .{v.refused && v.new_value && <> <span className="tabular font-semibold">{v.new_value}</span> applies.</>}
              </p>
              <p className="mt-0.5 text-muted [overflow-wrap:anywhere]">This document says: {v.quote}</p>
            </li>
          );
        })}
      </ul>
      <p className="mt-2 text-caption text-muted">
        {items.some((v) => v.decided)
          ? "Replace this document with a new version to clear this notice."
          : "The change is waiting for a decision. If it is approved, replace this document with a new version."}
      </p>
    </div>
  );
}
