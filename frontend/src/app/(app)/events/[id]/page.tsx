"use client";

// Operational event detail: payload, correlated events, triggered brief, acknowledge action.
import Link from "next/link";
import { use, useEffect, useState } from "react";
import type { OperationalEvent } from "@/lib/types";
import { getEvent, ackEvent, isNotFound } from "@/lib/api";
import { getMe } from "@/lib/auth";
import { Button, ButtonLink, NotFoundState, PageHeader, StatusBadge, Timestamp, statusTone } from "@/components/ui";
import { RouteSkeleton } from "@/components/route-skeleton";
import { plainError, relativeTime, triggerLabel } from "@/lib/utils";
import { label } from "@/lib/labels";

import { Icon } from "@/components/icon";

// Payload keys the header and the details card already show.
const SHOWN_ELSEWHERE = new Set(["site_id", "asset_id", "event_id", "event_type", "occurred_at", "priority", "source_system"]);
const ISO_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/;
const CODED = /^[a-z]+(_[a-z]+)*$/;

/** A payload value in words: a time as UTC, a list joined, a code labelled, a person by name. */
function PayloadValue({ value, people }: { value: unknown; people: Record<string, string> }) {
  if (value == null || value === "") return <span className="text-muted">None</span>;
  if (Array.isArray(value)) return <>{value.map(String).join(", ")}</>;
  if (typeof value === "object") return <>{JSON.stringify(value)}</>;
  const text = String(value);
  if (people[text]) return <span title={text}>{people[text]}</span>;
  if (ISO_TIME.test(text)) return <Timestamp value={text} relative={false} />;
  if (CODED.test(text)) return <>{label(text)}</>;
  return <>{text}</>;
}

export default function EventDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [event, setEvent] = useState<OperationalEvent | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [acking, setAcking] = useState(false);
  const [ackError, setAckError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    getEvent(id)
      .then(({ data }) => { if (alive) { setEvent(data); setLoading(false); } })
      .catch((e) => {
        if (!alive) return;
        // A missing event is the not-found state, not an error a retry could fix.
        if (!isNotFound(e)) setLoadError(e instanceof Error ? plainError(e) : String(e));
        setLoading(false);
      });
    return () => { alive = false; };
  }, [id, reload]);

  async function handleAck() {
    setAcking(true);
    setAckError(null);
    try {
      const user = await getMe();
      if (!user) throw new Error("Sign in again before acknowledging this event.");
      await ackEvent(id, { user_id: user.user_id, role: user.role });
      setEvent((e) => e ? { ...e, acknowledged: true, acknowledged_at: new Date().toISOString(), acknowledged_by: e.acknowledged_by ?? "you", can_ack: false } : e);
    } catch (error) {
      setAckError(error instanceof Error ? plainError(error) : "Could not acknowledge this event.");
    } finally {
      setAcking(false);
    }
  }

  const people = event?.people ?? {};
  const siteName = event?.site_name ?? event?.site_id ?? null;
  const source = typeof event?.payload.source_system === "string" ? event.payload.source_system : null;
  const correlated = event?.correlated_events
    ?? (event?.correlated_event_ids ?? []).map((cid) => ({ event_id: cid, event_type: "", occurred_at: "" }));

  return (
    <div data-testid="event-detail-workspace" className="mx-auto max-w-[1400px]">
      <Link href="/events" className="inline-flex min-h-11 items-center gap-1.5 text-body text-muted hover:text-ink sm:min-h-0">
        <Icon name="caret-left" size={15} />
        Events
      </Link>

      {loading && <div className="mt-4"><RouteSkeleton back={false} /></div>}

      {!loading && loadError && (
        <section role="alert" className="mt-6 rounded-xl border border-line bg-surface p-8 text-center">
          <p className="text-body font-medium text-ink">Couldn&apos;t load this event.</p>
          <p className="mt-1 text-caption text-muted">{loadError}</p>
          <Button className="mt-4" onClick={() => { setLoading(true); setLoadError(null); setReload((n) => n + 1); }}>Retry</Button>
        </section>
      )}

      {!loading && !loadError && !event && (
        <div className="mt-6"><NotFoundState as="h1" what="event" id={id} back={{ label: "Back to events", href: "/events" }} /></div>
      )}

      {event && (
        <>
          <div data-testid="event-summary" className="mt-4 rounded-xl border border-line bg-surface px-4 py-5 shadow-sm sm:px-5">
            <PageHeader
              compact
              title={triggerLabel(event.event_type)}
              lede={
                <>
                  {event.asset_id && (
                    <Link href={`/assets/${encodeURIComponent(event.asset_id)}`} className="tabular text-link hover:underline">{event.asset_id}</Link>
                  )}
                  {event.asset_id && ", "}
                  {relativeTime(event.occurred_at)}
                  {siteName && `, ${siteName}`}
                </>
              }
              actions={
                <>
                  <StatusBadge tone={statusTone(event.priority)}>{label(event.priority)}</StatusBadge>
                  {event.event_subtype === "recurring" && <StatusBadge tone="caution">Recurring</StatusBadge>}
                  {event.acknowledged && <StatusBadge tone="verified">Acknowledged</StatusBadge>}
                </>
              }
            />
          </div>

          <div data-testid="event-detail-columns" className="fluid-tile-pair mt-6">
            <div className="min-w-0 space-y-6">
              {event.brief_id && (
                <Link href={`/briefs/${encodeURIComponent(event.brief_id)}`} className="flex min-h-14 items-center justify-between gap-4 rounded-xl border border-line bg-surface px-4 py-3 text-body shadow-sm transition-colors hover:bg-surface-2 sm:px-5">
                  <span className="min-w-0">Triggered brief <span className="tabular break-all font-semibold text-link">{event.brief_id}</span></span>
                  <span className="shrink-0 text-caption font-semibold text-link">Open brief</span>
                </Link>
              )}

              {/* A work order is where tacit knowledge gets captured (Layer 6): the micro-interview
                  and the voice note both key on its id, and nothing else in the app linked to them. */}
              {typeof event.payload.work_order_id === "string" && event.payload.work_order_id && (
                <section data-testid="work-order-capture" className="rounded-xl border border-line bg-surface px-4 py-4 shadow-sm sm:px-5">
                  <h2 className="text-sm font-semibold text-ink">Capture knowledge from <span className="tabular">{event.payload.work_order_id}</span></h2>
                  <p className="mt-0.5 text-caption text-muted">Answer the micro-interview or record a voice note. Both go to quarantine for engineering review.</p>
                  <div className="mt-3 flex flex-wrap gap-2">
                    <ButtonLink href={`/field/elicitation/${encodeURIComponent(event.payload.work_order_id)}`} variant="primary" className="h-11 sm:h-9">Knowledge capture</ButtonLink>
                    <ButtonLink href={`/field/voice/${encodeURIComponent(event.payload.work_order_id)}`} className="h-11 sm:h-9">Voice note</ButtonLink>
                  </div>
                </section>
              )}

              <section className="overflow-hidden rounded-xl border border-line bg-surface shadow-sm">
                <div className="border-b border-line px-4 py-4 sm:px-5">
                  <h2 className="text-sm font-semibold text-ink">Event payload</h2>
                  <p className="mt-0.5 text-caption text-muted">Operational values captured when this event occurred.</p>
                </div>
                {(() => {
                  // An unset value is left out, not shown as "None" ("Subtype None").
                  const entries = Object.entries(event.payload).filter(([key, v]) => !SHOWN_ELSEWHERE.has(key) && v != null && v !== "");
                  return entries.length === 0 ? (
                    <p className="px-4 py-10 text-center text-body text-muted sm:px-5">No further values recorded.</p>
                  ) : (
                    <dl className="divide-y divide-line">
                      {entries.map(([key, value]) => (
                        <div key={key} className="grid gap-1 px-4 py-3.5 sm:grid-cols-[minmax(140px,0.35fr)_minmax(0,1fr)] sm:gap-4 sm:px-5">
                          {/* A value shown as a person's name drops the "ID" from its label ("Incoming shift lead"). */}
                          <dt className="text-caption font-medium text-muted">{label(typeof value === "string" && people[value] ? key.replace(/_id$/, "") : key)}</dt>
                          <dd className="min-w-0 break-words text-caption font-medium text-ink"><PayloadValue value={value} people={people} /></dd>
                        </div>
                      ))}
                    </dl>
                  );
                })()}
              </section>
            </div>

            <aside className="h-auto! self-start overflow-hidden rounded-xl border border-line bg-surface shadow-sm">
              <div className="border-b border-line px-4 py-4 sm:px-5">
                <h2 className="text-sm font-semibold text-ink">Event details</h2>
                <p className="mt-0.5 text-caption text-muted">Source, timing, and review state.</p>
              </div>
              <dl className="divide-y divide-line px-4 sm:px-5">
                <div className="py-3.5">
                  <dt className="text-label text-muted">Asset</dt>
                  <dd className="mt-1 text-caption font-semibold">
                    {event.asset_id
                      ? <Link href={`/assets/${encodeURIComponent(event.asset_id)}`} className="tabular text-link hover:underline">{event.asset_id}</Link>
                      : <span className="text-ink">Site-wide</span>}
                  </dd>
                </div>
                {source && (
                  <div className="py-3.5">
                    <dt className="text-label text-muted">Source system</dt>
                    <dd className="mt-1 text-caption font-medium text-ink">{source}</dd>
                  </div>
                )}
                <div className="py-3.5">
                  <dt className="text-label text-muted">Subtype</dt>
                  <dd className="mt-1 text-caption font-medium text-ink">{event.event_subtype ? label(event.event_subtype) : "None"}</dd>
                </div>
                <div className="py-3.5">
                  <dt className="text-label text-muted">Site</dt>
                  <dd className="mt-1 text-caption font-medium text-ink">{siteName ?? "None"}</dd>
                </div>
                <div className="py-3.5">
                  <dt className="text-label text-muted">Occurred</dt>
                  <dd className="mt-1"><Timestamp value={event.occurred_at} /></dd>
                </div>
              </dl>

              {correlated.length > 0 && (
                <section className="border-t border-line px-4 py-4 sm:px-5">
                  <h3 className="text-label font-semibold text-muted">Correlated events</h3>
                  <p className="mt-0.5 text-caption text-muted">The same plant event, reported by another system.</p>
                  <ul className="mt-2 space-y-1">
                    {correlated.map((c) => (
                      <li key={c.event_id}>
                        <Link href={`/events/${encodeURIComponent(c.event_id)}`} className="inline-flex min-h-11 flex-col justify-center text-caption hover:underline sm:min-h-0">
                          <span className="font-semibold text-link">{c.event_type ? label(c.event_type) : c.event_id}</span>
                          {c.occurred_at && <span className="text-muted">{relativeTime(c.occurred_at)}</span>}
                        </Link>
                      </li>
                    ))}
                  </ul>
                </section>
              )}

              {(event.acknowledged || event.can_ack || ackError) && (
                <div className="border-t border-line px-4 py-4 sm:px-5">
                  {event.acknowledged ? (
                    <p className="text-caption text-verified">
                      Acknowledged{event.acknowledged_by && <> by <span className="font-semibold">{event.acknowledged_by}</span></>}
                      {event.acknowledged_at && <>, {relativeTime(event.acknowledged_at)}</>}
                    </p>
                  ) : (
                    <Button className="h-11 w-full sm:w-auto" variant="primary" onClick={handleAck} disabled={acking}>
                      {acking ? "Acknowledging…" : "Acknowledge event"}
                    </Button>
                  )}
                  {ackError && <p role="alert" className="mt-2 text-caption text-danger">{ackError}</p>}
                </div>
              )}
            </aside>
          </div>
        </>
      )}
    </div>
  );
}
