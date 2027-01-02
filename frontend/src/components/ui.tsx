"use client";

import Link from "next/link";
import type { AuthorityLevel, BriefSource } from "@/lib/types";
import { authorityDescription, authorityLabel, cn, isFieldNote, plainError } from "@/lib/utils";
import { fmtRelTime } from "@/lib/format";
import { useCountUp } from "@/lib/motion";
import { KpiCardSkeleton, Skeleton } from "@/components/skeleton";
import { createContext, useContext, useEffect, useId, useMemo, useRef, useState } from "react";

import { Icon, type IconName, LinkArrow } from "@/components/icon";
import { ViewFileLink } from "@/components/view-file-link";
type Tone = "danger" | "caution" | "verified" | "info" | "validation" | "neutral";

/**
 * Exact value primary, relative time as the hint beneath.
 * Review item 28: "1d ago" is not enough for a compliance audit. Every
 * endpoint returns ISO-8601 with microsecond precision, so this is pure
 * formatting.
 */
export function Timestamp({
  value,
  relative = true,
  className,
}: {
  value: string | null | undefined;
  relative?: boolean;
  className?: string;
}) {
  if (!value) return <span className="text-muted">—</span>;
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return <span className="text-muted">—</span>;

  const pad = (n: number) => String(n).padStart(2, "0");
  const exact =
    `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ` +
    `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())} UTC`; // say so: an IST reader took 14:03 as local

  return (
    <span title={value} className={cn("inline-flex flex-col leading-tight", className)}>
      {/* One line: in a narrow column "UTC" used to wrap alone onto its own line. */}
      <span className="tabular whitespace-nowrap text-body text-ink">{exact}</span>
      {relative && <span className="text-caption text-muted">{fmtRelTime(value)}</span>}
    </span>
  );
}

export { statusTone } from "@/lib/status-tone";


/**
 * Truncate only when necessary, always expose the full value.
 * Review items 16, 18, 35, 37: truncation currently hides the one field that
 * identifies the record.
 */
export function Truncate({
  text,
  lines = 1,
  className,
}: {
  text: string | null | undefined;
  lines?: 1 | 2;
  className?: string;
}) {
  if (!text) return <span className="text-muted">—</span>;
  return (
    <span
      title={text}
      className={cn(lines === 2 ? "line-clamp-2" : "block truncate", "min-w-0", className)}
    >
      {text}
    </span>
  );
}

/**
 * A total and its own breakdown are distinct groups, not inline siblings.
 * Review item 9: /assets showed "Registered 4" beside the per-class counts
 * that sum to it, so the total read as just another class.
 */
export function KpiGroup({
  total,
  breakdown,
  breakdownLabel,
}: {
  total: { label: string; value: React.ReactNode };
  breakdown: { label: string; value: React.ReactNode }[];
  breakdownLabel?: string;
}) {
  return (
    <div className="flex flex-wrap items-stretch overflow-hidden border border-line bg-surface">
      <div data-testid="kpi-total" className="border-line px-5 py-4 sm:border-r">
        <div className="text-label uppercase tracking-wide text-muted">{total.label}</div>
        <div className="display mt-1 text-hero text-ink">{total.value}</div>
      </div>
      <div data-testid="kpi-breakdown" className="flex min-w-0 flex-1 flex-col px-5 py-4">
        {breakdownLabel && (
          <div className="mb-2 text-label uppercase tracking-wide text-muted">{breakdownLabel}</div>
        )}
        <div className="flex flex-wrap gap-x-8 gap-y-3">
          {breakdown.map((b) => (
            <div key={b.label} className="min-w-0">
              <Truncate text={b.label} className="text-caption text-muted" />
              <div className="display mt-0.5 text-title text-ink">{b.value}</div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

const TONE_STYLE: Record<Tone, string> = {
  danger: "text-danger-ink bg-[color-mix(in_srgb,var(--danger)_14%,transparent)]",
  caution: "text-caution-ink bg-[color-mix(in_srgb,var(--caution)_16%,transparent)]",
  verified: "text-verified-ink bg-[color-mix(in_srgb,var(--verified)_15%,transparent)]",
  info: "text-info bg-[color-mix(in_srgb,var(--info)_14%,transparent)]",
  validation: "text-validation bg-[color-mix(in_srgb,var(--validation)_14%,transparent)]",
  // No border: with one it looked exactly like an AuthorityBadge tag beside it.
  // A muted wash, not surface-2: on a surface-2 card (an acknowledged brief, a source card) the box vanished.
  neutral: "text-muted bg-[color-mix(in_srgb,var(--muted)_12%,transparent)]",
};

/** Status pill. A category (criticality, priority, severity, verification) is a tinted box with
 *  coloured text; its words carry the meaning, so it needs no dot. Pass `dot` (a small square) only for live state
 *  that can change while you look (service health, a breaker, an overdue item): a
 *  dot on every label made the dots mean nothing. */
export function StatusBadge({
  tone,
  children,
  dot = false,
  pulse = false,
}: {
  tone: Tone;
  children: React.ReactNode;
  dot?: boolean;
  /** Subtle attention pulse on the dot — reserve for overdue/critical items. */
  pulse?: boolean;
}) {
  return (
    <span
      className={cn(
        // min-h (not fixed h) so a long label wraps *inside* the pill instead of
        // spilling out of it; single-line badges are unchanged at 22px.
        "inline-flex min-h-[22px] items-center gap-1.5 px-2 py-0.5 text-label font-semibold leading-tight",
        TONE_STYLE[tone],
      )}
    >
      {dot && <span className={cn("size-1.5 shrink-0 bg-current", pulse && "animate-pulse")} aria-hidden="true" />}
      {children}
    </span>
  );
}

/** Text with asset tags kept whole: "DEMO-PSV-1102" broke at its hyphen on a phone. */
export function KeepTags({ text }: { text: string }) {
  return <>{text.split(/(\b[A-Z][A-Z0-9]*-[A-Z0-9][\w-]*)/).map((part, i) => (i % 2 ? <span key={i} className="whitespace-nowrap">{part}</span> : part))}</>;
}

/** Neutral mono chip carrying the authority level of a source. */
export function AuthorityBadge({ level }: { level: AuthorityLevel }) {
  // `title` is supplementary: the visible label already names the source class ("OEM"); the hover
  // text adds which way the scale runs, which the label cannot fit.
  return (
    <span
      title={authorityDescription(level)}
      // Never squeezed: beside a long chip it used to wrap to "L5 / Field"; the chip truncates instead.
      className="tabular inline-flex h-[22px] shrink-0 items-center whitespace-nowrap rounded-md border border-line bg-surface-2 px-2 text-label font-medium text-ink"
    >
      {authorityLabel(level)}
    </span>
  );
}

/** Source reference chip — links to the vault document (accent-tinted). */
export function SourceChip({
  children,
  quarantine = false,
}: {
  children: React.ReactNode;
  quarantine?: boolean;
}) {
  return (
    <span
      className={cn(
        // max-w-full + truncate: a long unbroken id clipped its card on a phone instead of ending in "…".
        "source-chip tabular inline-flex h-[22px] max-w-full items-center gap-1.5 rounded-md border px-2 text-label font-medium",
        quarantine
          ? "border-[color-mix(in_srgb,var(--caution)_35%,var(--line))] text-caution"
          // A step toward ink: plain --accent measured 4.45:1 for this 11 px id, just under AA.
          : "border-[color-mix(in_srgb,var(--accent)_28%,var(--line))] text-[color-mix(in_srgb,var(--accent)_85%,var(--ink))]",
      )}
    >
      <span className="min-w-0 truncate" title={typeof children === "string" ? children : undefined}>{children}</span>
    </span>
  );
}

/** Centered confirm dialog over a dimmed backdrop — refero: Medium/Clipchamp/Mercury confirms.
 *  Used for consequential writes (promote/dispute). Backdrop + Esc dismiss; focus trap; actions in children. */
export function Modal({
  title,
  onClose,
  wide,
  children,
}: {
  title: string;
  onClose: () => void;
  /** Nearly the whole window, for something to read rather than a question to answer. */
  wide?: boolean;
  children: React.ReactNode;
}) {
  const panelRef = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const previouslyFocused = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    previouslyFocused.current = document.activeElement as HTMLElement | null;
    const panel = panelRef.current;
    if (!panel) return;

    const focusables = () =>
      Array.from(
        panel.querySelectorAll<HTMLElement>(
          'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
        ),
      ).filter((el) => !el.hasAttribute("disabled") && el.tabIndex !== -1);

    const first = focusables()[0];
    (first ?? panel).focus();

    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        e.preventDefault();
        onCloseRef.current();
        return;
      }
      if (e.key !== "Tab" || !panelRef.current) return;
      const list = focusables();
      if (list.length === 0) {
        e.preventDefault();
        return;
      }
      const firstEl = list[0];
      const lastEl = list[list.length - 1];
      if (e.shiftKey && document.activeElement === firstEl) {
        e.preventDefault();
        lastEl.focus();
      } else if (!e.shiftKey && document.activeElement === lastEl) {
        e.preventDefault();
        firstEl.focus();
      }
    }

    document.addEventListener("keydown", onKeyDown);
    // No scroll lock. `overflow: hidden` on <html> takes the document out of the
    // scrollport, which kills `position: sticky` everywhere — measured live: the nav
    // rail jumped to railTop -900 the instant an overlay opened. Overlays are
    // position:fixed and their scroll panes use overscroll-contain, so the page
    // staying scrollable behind them is harmless; a broken rail is not.
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      previouslyFocused.current?.focus?.();
    };
  }, []);

  // z-[200] tops every other overlay on purpose: action modals stack ON a slide-in panel
  // (quarantine ItemPanel is z-[100]), and underneath it the panel's scrim both dimmed the
  // modal and swallowed its clicks. A modal is the last thing opened, so it is always topmost.
  return (
    <div className="fixed inset-0 z-[200] grid place-items-center p-4" role="dialog" aria-modal="true" aria-labelledby={titleId}>
      <button type="button" className="absolute inset-0 animate-[overlay-in_150ms_ease-out] bg-[var(--scrim)]" aria-label="Close dialog" onClick={onClose} />
      <div
        ref={panelRef}
        tabIndex={-1}
        className={cn("relative w-full animate-[panel-in_150ms_ease-out] overflow-y-auto overscroll-contain rounded-xl border border-line bg-surface p-5 shadow-xl outline-none", wide ? "max-w-5xl" : "max-w-md")}
      >
        <div className="flex items-center justify-between gap-3">
          <h2 id={titleId} className="min-w-0 break-words text-sm font-semibold">{title}</h2>
          <CloseButton onClick={onClose} />
        </div>
        <div className="mt-4">{children}</div>
      </div>
    </div>
  );
}

/** The "x" of every panel and dialog. The negative margins put the mark itself on the box's
 *  padding edge, level with the title's first line; on a touch screen the tap area is 44 px. */
export function CloseButton({ onClick, label = "Close" }: { onClick: () => void; label?: string }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      className="nodrag relative -my-1 -mr-1.75 grid size-7 shrink-0 place-items-center text-muted transition-colors hover:bg-surface-2 hover:text-ink pointer-coarse:before:absolute pointer-coarse:before:-inset-2"
    >
      <Icon name="x" size={14} />
    </button>
  );
}

type ButtonVariant = "primary" | "ghost" | "danger" | "ghost-danger" | "cancel";

/** One chrome for every button-shaped control, filled or not. `fill-hover` (globals.css)
 *  changes its colour on hover. */
const BUTTON_CHROME =
  "fill-hover button-size inline-flex items-center justify-center gap-2 text-body font-semibold transition-[transform,background-color,border-color,color] duration-150 ease-out active:scale-[0.98]";

const BUTTON_VARIANT: Record<ButtonVariant, string> = {
  primary: "bg-accent text-on-accent",
  danger: "bg-danger text-on-danger",
  // A white fill, not none: an unfilled ghost button took the page grey and read as a hole in it.
  ghost: "border border-line bg-surface text-ink",
  // An outlined destructive action beside a ghost one (Reject beside Confirm). A `text-danger`
  // className lost to the ghost variant's `text-ink`: `cn` joins classes, it does not merge them.
  "ghost-danger": "border border-line bg-surface text-danger",
  // The way out of a dialog or a form: grey, as a white button on a white card reads as text in a frame.
  cancel: "border border-line bg-[color-mix(in_srgb,var(--ink)_10%,var(--surface))] text-ink",
};

/** The shared button chrome for an element that cannot be `Button` or `ButtonLink`, such as a
 *  `data:` download anchor. */
export const buttonClass = (variant: ButtonVariant = "ghost") => cn(BUTTON_CHROME, BUTTON_VARIANT[variant]);

/** A choice among a few boxes (a filter, a rating, an example): filled when chosen, and hover
 *  previews that fill. */
export const choiceClass = (on: boolean) =>
  on
    ? "border-accent bg-accent-soft text-accent-on-soft"
    : "fill-hover border-line bg-surface text-muted [--on-fill-hover:var(--accent-on-soft)] [--fill-hover:var(--accent-soft)]";

export function Button({
  variant = "ghost",
  className,
  children,
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & { variant?: ButtonVariant }) {
  return (
    <button
      className={cn(BUTTON_CHROME, "disabled:pointer-events-none disabled:opacity-50", BUTTON_VARIANT[variant], className)}
      {...props}
    >
      {children}
    </button>
  );
}

/** Link that reads as a Button — same chrome, same hover. Next's <Link>
 *  cannot be produced by <Button>, which renders a real <button>. */
export function ButtonLink({
  variant = "ghost",
  className,
  children,
  href,
  ...props
}: Omit<React.ComponentProps<typeof Link>, "href"> & { href: string; variant?: ButtonVariant }) {
  return (
    <Link href={href} className={cn(BUTTON_CHROME, BUTTON_VARIANT[variant], className)} {...props}>
      {children}
    </Link>
  );
}

/** The way back to the parent page, above the title of every sub page: a box the size of the header's
 *  own actions, so it reads as a control. Named after the page it opens. */
export function BackLink({ href, className, children }: { href: string; className?: string; children: React.ReactNode }) {
  return (
    <div className={cn("page-actions print:hidden", className)}>
      <ButtonLink href={href} className="text-caption">
        <Icon name="caret-left" size={14} />
        {children}
      </ButtonLink>
    </div>
  );
}

// ─── Sparkline ───────────────────────────────────────────────────────────────

/** Inline trend line — pure SVG so ui.tsx stays free of the chart bundle.
 *  Colored via currentColor: wrap in a text-* tone class. */
export function Sparkline({
  data,
  width = 88,
  height = 26,
  className,
}: {
  data: number[];
  width?: number;
  height?: number;
  className?: string;
}) {
  if (data.length < 2) return null;
  const min = Math.min(...data);
  const span = Math.max(...data) - min || 1;
  const points = data
    .map((v, i) => `${((i / (data.length - 1)) * (width - 2) + 1).toFixed(1)},${(height - 2 - ((v - min) / span) * (height - 4)).toFixed(1)}`)
    .join(" ");
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} className={cn("shrink-0", className)} aria-hidden="true">
      <polyline points={points} fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

// ─── KpiCard (Task 4) ────────────────────────────────────────────────────────

/** Executive KPI tile — display numeral, label and optional threshold colour.
 *  Numeric values count up on change. */
export function KpiCard({
  label,
  value,
  tone,
  sub,
  icon,
  onClick,
  href,
  loading = false,
}: {
  label: string;
  /** null/undefined renders an em dash — no metric ever shows "NaN"/"undefined". */
  value: string | number | null | undefined;
  tone?: "accent" | "danger" | "caution" | "verified" | "info" | "neutral";
  sub?: string;
  icon?: React.ReactNode;
  onClick?: () => void;
  /** Renders the tile as a Link with the interactive hover treatment. */
  href?: string;
  /** Renders KpiCardSkeleton with identical geometry (zero layout shift). */
  loading?: boolean;
}) {
  // One loud colour per row, as on the landing: the numeral stays ink unless the
  // metric is the lead (accent) or an actual alarm (danger). Every other tone is
  // carried by the square marker beside the label, in form as well as colour.
  const valueColor =
    tone === "accent" ? "text-accent" :
    tone === "danger" ? "text-danger" :
    "text-ink";
  const markerStyle =
    tone === "accent" ? "bg-accent" :
    tone === "danger" ? "bg-danger" :
    tone === "caution" ? "bg-caution" :
    tone === "verified" ? "bg-verified" :
    tone === "info" ? "bg-info" :
    "bg-line";

  const numeric = typeof value === "number" ? value : null;
  const shown = useCountUp(numeric ?? 0);
  const display = numeric === null ? (value ?? "—") : Math.round(shown).toLocaleString();
  const isWord = typeof value === "string" && /[a-z]/i.test(value) && !/\d/.test(value);

  if (loading) return <KpiCardSkeleton />;

  const inner = (
    <>
      <span className="flex items-start justify-between gap-3">
        {/* Marker on the first line, and the value pushed down: in a row where one label wraps and its
            neighbour does not, the numerals used to sit 17 px apart. */}
        <span className="flex items-start gap-2 text-label font-semibold uppercase tracking-[0.08em] text-muted">
          <span data-testid="kpi-accent" className={cn("mt-[0.45em] size-1.5 shrink-0", markerStyle)} aria-hidden="true" />
          {label}
        </span>
        {icon && <span className={cn("shrink-0", valueColor)} aria-hidden="true">{icon}</span>}
      </span>
      {/* A word ("Advisory") takes the smaller display size: at hero size it ran out of a phone-width tile. */}
      <span className={cn("display mt-auto pt-1.5", isWord ? "text-display" : "text-hero", valueColor)}>{display}</span>
      {/* The sub line is always laid out, so a tile without one keeps its value on the row's baseline. */}
      <span className="text-label text-muted" aria-hidden={sub ? undefined : true}>{sub ?? "\u00a0"}</span>
    </>
  );
  const base = "group relative flex min-h-[96px] w-full flex-col gap-0.5 overflow-hidden border border-line bg-surface px-5 py-4 text-left";
  // lp-cell: the orange hover for tiles, which also works inside a .mesh. Rows use the grey .row-hover.
  const interactive = "lp-cell cursor-pointer";

  if (href) {
    return (
      <Link href={href} className={cn(base, interactive)}>
        {inner}
      </Link>
    );
  }

  // Static stat tiles must not be announced as interactive controls.
  if (!onClick) return <div className={base}>{inner}</div>;

  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(base, interactive)}
    >
      {inner}
    </button>
  );
}

// ─── DataTable (Task 4) ──────────────────────────────────────────────────────

export interface TableColumn<T> {
  key: string;
  label: string;
  render?: (row: T) => React.ReactNode;
  className?: string;
  /** Enables the sort toggle; sorts on this value (defaults to row[key]). */
  sortValue?: (row: T) => string | number;
  sortable?: boolean;
  /** Numeric columns right-align in BOTH header and cell. */
  align?: "left" | "right";
  /**
   * TRAP: the table is `table-fixed`, where `max-width` on a cell is IGNORED and
   * only `width` counts. A `w-full` here means width:100%, so that column claims
   * the whole table and every sibling collapses to 0px -- the DOM still reports
   * five headers while the user sees one. This silently hid columns on six
   * tables. Use an explicit percentage (`w-[38%]`).
   */
}

/** Dense data table — optional tri-state column sort, client pagination
 *  (sticky header, "Showing X–Y of N"), optional empty state and row click. */
export function DataTable<T extends Record<string, unknown>>({
  columns,
  rows,
  keyFn,
  emptyState,
  pageSize,
  onRowClick,
  rowOpens = () => true,
  loading = false,
  loadingRow = 38,
  loadingRows = 10,
  toolbar,
  minWidth,
  pagerLabel,
}: {
  columns: TableColumn<T>[];
  rows: T[];
  keyFn: (row: T) => string;
  emptyState?: React.ReactNode;
  /** Paginate past this many rows. Omit for a short, known-small list. */
  pageSize?: number;
  onRowClick?: (row: T) => void;
  /** False for a row with nothing to open: it gets no hover and no click. */
  rowOpens?: (row: T) => boolean;
  /** Placeholder rows under the real header, so only the rows change when the data lands. */
  loading?: boolean;
  /** The usual height of a row, in px of the type scale, for a table whose rows hold more than one line. */
  loadingRow?: number;
  /** How many placeholder rows, for a table that is usually short. */
  loadingRows?: number;
  /** Filter/search row rendered above the header inside the table chrome. */
  toolbar?: React.ReactNode;
  /** Scroll width on a narrow screen, for tables whose fixed-width columns need more than 110 px each. */
  minWidth?: number;
  /** Names the pager's landmark when a page holds several paged tables ("Critical briefs pages"). */
  pagerLabel?: string;
}) {
  const [sort, setSort] = useState<{ key: string; dir: "asc" | "desc" } | null>(null);
  const [page, setPage] = useState(0);

  const sorted = useMemo(() => {
    if (!sort) return rows;
    const col = columns.find((c) => c.key === sort.key);
    const val = col?.sortValue ?? ((row: T) => row[sort.key] as string | number);
    return [...rows].sort((a, b) => {
      const av = val(a) ?? "";
      const bv = val(b) ?? "";
      const cmp = typeof av === "number" && typeof bv === "number" ? av - bv : String(av).localeCompare(String(bv));
      return sort.dir === "asc" ? cmp : -cmp;
    });
  }, [rows, sort, columns]);

  // The toolbar stays above a loading table and an empty result, and outside the horizontal
  // scroller: a reload used to remove the filter the person was typing in (focus fell to <body>),
  // and on a phone the tabs and search box scrolled off sideways with the columns.
  const toolbarRow = toolbar && <div className="flex items-center gap-2 border-b border-line bg-surface px-3 py-2">{toolbar}</div>;
  if (!loading && rows.length === 0 && emptyState) {
    return toolbar ? (
      <div className="border border-line bg-surface">
        {toolbarRow}
        <div className="bg-surface px-4 py-6">{emptyState}</div>
      </div>
    ) : <>{emptyState}</>;
  }

  const pages = pageSize ? Math.ceil(sorted.length / pageSize) : 1;
  const safePage = Math.min(page, pages - 1);
  const visible = pageSize ? sorted.slice(safePage * pageSize, (safePage + 1) * pageSize) : sorted;

  function toggleSort(key: string) {
    setPage(0);
    setSort((s) =>
      s?.key !== key ? { key, dir: "asc" } :
      s.dir === "asc" ? { key, dir: "desc" } :
      null,
    );
  }

  return (
    <div className="border border-line bg-surface" aria-busy={loading || undefined}>
      {toolbarRow}
      {/* A container, so a column can hide by the table's own width (`@xl:`): the rail makes the window's
          width say little about the space a table has. */}
      <div className="@container overflow-x-auto">
      {/* A floor per column, so a wide table scrolls inside its wrapper on a phone instead of
          crushing headers to three letters ("Fac", "Aut") with the last column clipped. */}
      <table className="w-full table-fixed text-body print:min-w-0!" style={{ minWidth: `calc(${minWidth ?? columns.length * 110} * var(--u))` }}>
        <thead>
          <tr className="border-b border-line bg-surface-2">
            {columns.map((col) => (
              <th
                key={col.key}
                aria-sort={sort?.key === col.key ? (sort.dir === "asc" ? "ascending" : "descending") : undefined}
                className={cn(
                  "sticky top-0 bg-surface-2 px-3 py-2.5 text-label font-semibold uppercase tracking-[0.08em] text-muted overflow-hidden",
                  col.align === "right" ? "text-right" : "text-left",
                  col.className,
                )}
              >
                {col.sortable || col.sortValue ? (
                  <button
                    type="button"
                    onClick={() => toggleSort(col.key)}
                    // Preflight resets text-transform on buttons, so sortable headers rendered in mixed case
                    // next to uppercase plain ones. 44 px tall on touch screens.
                    className={cn("inline-flex min-h-6 items-center gap-1 whitespace-nowrap uppercase tracking-[inherit] print:whitespace-normal hover:text-ink", col.align === "right" && "flex-row-reverse")}
                  >
                    {col.label}
                    {/* Review item 7: an up-caret on an unsorted column reads as
                        "sorted ascending". Inactive columns get a neutral
                        two-way glyph; only the sorted one claims a direction. */}
                    {sort?.key === col.key ? (
                      <Icon data-sort-dir={sort.dir} name={sort.dir === "desc" ? "caret-down" : "caret-up"} size={11} />
                    ) : (
                      <Icon name="caret-up-down" size={11} className="opacity-40" />
                    )}
                  </button>
                ) : (
                  col.label
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {loading && Array.from({ length: loadingRows }).map((_, r) => (
            <tr key={r} aria-hidden="true" className="border-b border-line/60 last:border-0" style={{ height: `calc(${loadingRow} * var(--u))` }}>
              {columns.map((col) => (
                <td key={col.key} className={cn("px-3 py-3 align-top", col.className)}>
                  <Skeleton className={cn("h-3.5 w-3/4", col.align === "right" && "ml-auto")} />
                </td>
              ))}
            </tr>
          ))}
          {!loading && visible.map((row) => {
            const open = onRowClick && rowOpens(row) ? onRowClick : undefined;
            return (
            <tr
              key={keyFn(row)}
              // A link or button in the row does its own job; only the rest of the row opens it.
              onClick={open && ((e) => { if (!(e.target as Element).closest("a, button")) open(row); })}
              className={cn(
                "border-b border-line/60 bg-surface last:border-0",
                open && "row-hover cursor-pointer",
              )}
            >
              {columns.map((col) => (
                <td key={col.key} className={cn("px-3 py-2 align-top overflow-hidden", col.align === "right" && "text-right", col.className)}>
                  {col.render ? col.render(row) : String(row[col.key] ?? "")}
                </td>
              ))}
            </tr>
            );
          })}
        </tbody>
      </table>
      </div>
      {!loading && pageSize && sorted.length > pageSize && (
        <Pager
          inside
          label={pagerLabel}
          start={safePage * pageSize + 1}
          end={Math.min((safePage + 1) * pageSize, sorted.length)}
          total={sorted.length}
          prev={safePage === 0 ? null : () => setPage(safePage - 1)}
          next={safePage >= pages - 1 ? null : () => setPage(safePage + 1)}
        />
      )}
    </div>
  );
}

// ─── Pager ───────────────────────────────────────────────────────────────────

/** A page step: an href when the page lives in a server-rendered URL, a handler on the client, or
 *  null where there is no page that way (the button shows, disabled). */
type PagerStep = string | (() => void) | null;

const PAGER_BUTTON = "h-7 px-2.5 text-caption";

function PagerButton({ step, children }: { step: PagerStep; children: string }) {
  return typeof step === "string" ? (
    <ButtonLink href={step} className={PAGER_BUTTON}>{children}</ButtonLink>
  ) : (
    <Button className={PAGER_BUTTON} disabled={!step} onClick={step ?? undefined}>{children}</Button>
  );
}

/** The one footer for every paged list: the range shown, then Prev and Next. It sits under the
 *  table and closes its border (`inside` when it is drawn within the table's own border). Three
 *  pages had three designs, a text link pair among them. */
export function Pager({
  start,
  end,
  total,
  prev,
  next,
  label = "Pages",
  inside = false,
}: {
  start: number;
  end: number;
  total: number;
  prev: PagerStep;
  next: PagerStep;
  label?: string;
  inside?: boolean;
}) {
  return (
    <nav
      aria-label={label}
      className={cn("flex items-center justify-between gap-3 border-line bg-surface-2 px-3 py-2", inside ? "border-t" : "border-x border-b")}
    >
      <span className="tabular text-label text-muted">
        Showing {start.toLocaleString()}–{end.toLocaleString()} of {total.toLocaleString()}
      </span>
      <span className="flex gap-1">
        <PagerButton step={prev}>Prev</PagerButton>
        <PagerButton step={next}>Next</PagerButton>
      </span>
    </nav>
  );
}

// ─── FilterTabs (Task 4) ─────────────────────────────────────────────────────

/** Up to this many options show as a segmented row; past it they collapse into one dropdown
 *  (the audit trail's eleven entity types wrapped into a two-row wall of buttons). */
const FILTER_TABS_MAX = 5;

/** Segmented control for list filtering; a dropdown when the options outgrow one short row. */
export function FilterTabs({
  tabs,
  active,
  onChange,
  label = "Filters",
}: {
  /** A null count is still loading: its box is held, so the row does not grow when the number lands. */
  tabs: Array<{ key: string; label: string; count?: number | null }>;
  active: string;
  onChange: (key: string) => void;
  /** Names the group for a screen reader; two groups on one page need two names. */
  label?: string;
}) {
  if (tabs.length > FILTER_TABS_MAX) {
    return (
      <select
        aria-label={label}
        value={active}
        onChange={(e) => onChange(e.target.value)}
        className={cn(
          "h-9 max-w-full border px-3 text-caption font-semibold outline-none focus-visible:border-accent",
          // Filled while it narrows the list, like a chosen tab; the first option is "everything".
          active !== tabs[0]?.key ? "border-accent bg-accent-soft text-accent-on-soft" : "border-line bg-surface text-ink",
        )}
      >
        {tabs.map((tab) => (
          <option key={tab.key} value={tab.key}>
            {tab.count != null ? `${tab.label} (${tab.count})` : tab.label}
          </option>
        ))}
      </select>
    );
  }
  return (
    // Mobile: single-row horizontal scroll (wrapping breaks the segmented look);
    // sm+: wrap as before.
    // Each tab draws its own border, overlapping its neighbours by a pixel: a `bg-line` container
    // showing through a `gap-px` painted the empty end of a wrapped row as a grey slab.
    <div role="group" aria-label={label} className="flex w-fit max-w-full overflow-x-auto pl-px pt-px sm:flex-wrap">
      {tabs.map((tab) => {
        const on = active === tab.key;
        return (
          <button
            key={tab.key}
            type="button"
            aria-pressed={on}
            onClick={() => onChange(tab.key)}
            className={cn(
              // Inset focus ring: the scrolling wrapper clipped an outside outline to a thin line.
              // 44 px on touch screens, 32 px from sm up.
              "-ml-px -mt-px flex h-8 shrink-0 items-center gap-1.5 border px-3 text-caption font-semibold transition-colors focus-visible:outline-offset-[-2px]",
              // The chosen filter is a filled box, the way a chosen class or session is elsewhere,
              // not a hairline on its top edge. z-10 puts its accent border over the neighbours'.
              choiceClass(on),
              on && "relative z-10",
            )}
          >
            <span className="inline-flex items-center gap-1.5">
              {tab.label}
              {tab.count !== undefined && (
                <span className={cn("tabular px-1.5 text-label", on ? "bg-surface text-accent" : "bg-surface-2 text-muted")}>
                  {tab.count ?? <span className="block w-[2ch]" aria-hidden="true">&nbsp;</span>}
                </span>
              )}
            </span>
          </button>
        );
      })}
    </div>
  );
}

// ─── Timeline (Task 4) ───────────────────────────────────────────────────────

export interface TimelineEvent {
  id: string;
  timestamp: string;
  label: string;
  description?: string;
  tone?: "danger" | "caution" | "verified" | "info" | "neutral";
  meta?: string;
}

/** Vertical event spine with a time gutter. Pure CSS, no library. */
export function Timeline({ events }: { events: TimelineEvent[] }) {
  if (events.length === 0) return <EmptyState message="No events to show." />;
  return (
    <ol className="relative space-y-4 pl-6">
      {/* spine — centered on the dots (both at x=8px) */}
      <div className="absolute inset-y-0 left-[7px] w-0.5 bg-line" aria-hidden="true" />
      {events.map((ev) => {
        const dotColor =
          ev.tone === "danger" ? "bg-danger" :
          ev.tone === "caution" ? "bg-caution" :
          ev.tone === "verified" ? "bg-verified" :
          ev.tone === "info" ? "bg-info" :
          "bg-muted";
        return (
          <li key={ev.id} className="relative">
            <span
              className={cn("absolute -left-[20px] top-[5px] size-2 ring-2 ring-surface", dotColor)}
              aria-hidden="true"
            />
            <div>
              <div className="flex flex-wrap items-baseline gap-2">
                <span className="text-body font-semibold text-ink">{ev.label}</span>
                <time className="tabular text-label text-muted">{ev.timestamp}</time>
                {/* A small tag, so it reads (and wraps) as one unit, not as part of the timestamp. */}
                {ev.meta && (
                  <span className="whitespace-nowrap rounded border border-line px-1.5 text-label text-muted">{ev.meta}</span>
                )}
              </div>
              {ev.description && (
                <p className="mt-0.5 break-words text-caption leading-snug text-muted [overflow-wrap:anywhere]">{ev.description}</p>
              )}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

// ─── EvidenceLineage (Task 4) ────────────────────────────────────────────────

/** Collapsible source list — shown under RCA packs and briefs. */
export function EvidenceLineage({ sources }: { sources?: BriefSource[] }) {
  const [open, setOpen] = useState(false);
  const total = sources?.length ?? 0;
  if (total === 0) return null;

  return (
    <div className="rounded-lg border border-line bg-surface text-caption">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="row-hover flex min-h-11 w-full items-center justify-between px-3 py-2 font-semibold text-muted"
      >
        <span>Evidence lineage, {total} item{total !== 1 ? "s" : ""}</span>
        <Icon name="caret-down" size={14} className={cn("transition-transform", open && "rotate-180")} />
      </button>

      {open && (
        <div className="border-t border-line px-3 py-3 space-y-3">
          {sources && sources.length > 0 && (
            <div>
              <p className="mb-1.5 text-label font-bold uppercase tracking-[0.1em] text-muted">Sources</p>
              <ul className="space-y-2">
                {sources.map((s, i) => (
                  <li key={`${s.document_id}-${i}`} className="flex flex-wrap items-center gap-1.5">
                    {/* Chip and its badges wrap as one unit: on a phone "Unverified" sat alone on a line. */}
                    <span className="inline-flex max-w-full items-center gap-1.5">
                      <SourceChip quarantine={s.is_quarantine}>{s.title || s.document_id}</SourceChip>
                      <AuthorityBadge level={s.authority_level} />
                      {s.is_quarantine && (
                        <StatusBadge tone="caution">Unverified</StatusBadge>
                      )}
                    </span>
                    {(s.vault_url || isFieldNote(s.document_id)) && <ViewFileLink documentId={s.document_id} />}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// ─── ConfidenceMeter (Task 4) ────────────────────────────────────────────────

/** 0–1 confidence bar with verified / caution / danger banding. */
/** `value: null` means the model reported no confidence — NOT that confidence is zero.
 *  Coercing the two together is how a perfectly good answer ended up wearing a "0%" badge:
 *  ~23% of successful syntheses return no parseable CONFIDENCE marker. A meter cannot express
 *  "unknown", so this renders a plain unmeasured state instead of a bar at 0. */
export function ConfidenceMeter({ value }: { value: number | null }) {
  if (value == null) {
    return (
      <div className="flex items-center gap-2">
        <span className="text-label font-semibold text-muted">Confidence not reported</span>
        <span className="text-label text-muted">Judge this answer on its sources.</span>
      </div>
    );
  }
  const pct = Math.min(100, Math.max(0, Math.round(value * 100)));
  const tone =
    value >= 0.85 ? "bg-verified" :
    value >= 0.7 ? "bg-caution" :
    "bg-danger";
  const label =
    value >= 0.85 ? "verified" :
    value >= 0.7 ? "caution" :
    "danger";
  // The model's own score, so it must not say "verified": in Kairos that word means a person signed it off.
  const word = value >= 0.85 ? "High" : value >= 0.7 ? "Medium" : "Low";

  return (
    <div className="flex items-center gap-2">
      <div
        className="relative h-1.5 flex-1 bg-line"
        role="meter"
        aria-valuenow={pct}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label={`Confidence ${pct}%`}
      >
        <div className={cn("h-full", tone)} style={{ width: `${pct}%` }} />
      </div>
      <span className="tabular text-label font-semibold text-muted">{pct}%</span>
      <StatusBadge tone={label}>{word}</StatusBadge>
    </div>
  );
}

// ─── RefusalCard (Task 4) ────────────────────────────────────────────────────

/** Safety-critical explicit refusal — never a hedged answer. */
export function RefusalCard({
  reason,
  sources,
  escalateTo,
}: {
  reason?: string;
  sources?: BriefSource[];
  escalateTo?: string;
}) {
  return (
    <div
      role="alert"
      className="rounded-xl border border-danger/30 bg-[color-mix(in_srgb,var(--danger)_8%,var(--surface))] p-4 space-y-3"
    >
      <div className="flex items-start gap-2.5">
        <Icon name="warning" className="mt-0.5 size-4 shrink-0 text-danger" />
        <div>
          <p className="text-body font-semibold text-danger">Safety-critical query: sources returned for you to check</p>
          {reason && <p className="mt-0.5 text-caption text-muted">{reason}</p>}
        </div>
      </div>

      {/* Indented to the text column under the icon (its size and the gap). */}
      {sources && sources.length > 0 && (
        <div className="pl-6.5">
          <p className="mb-1.5 text-label font-bold uppercase tracking-[0.1em] text-muted">Relevant sources</p>
          <ul className="space-y-1.5">
            {sources.map((s, i) => (
              <li key={`${s.document_id}-${i}`} className="flex flex-wrap items-center gap-1.5">
                <span className="inline-flex max-w-full items-center gap-1.5">
                  <SourceChip quarantine={s.is_quarantine}>{s.title || s.document_id}</SourceChip>
                  <AuthorityBadge level={s.authority_level} />
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {escalateTo && (
        <p className="pl-6.5 text-caption text-muted">
          Escalate to: <span className="font-semibold text-ink">{escalateTo}</span>
        </p>
      )}
    </div>
  );
}

// ─── EmptyState (Task 4) ─────────────────────────────────────────────────────

/** The "i" at the top right of a page: what the page is for, one click away instead of above the content.
 *  The panel opens over the page, under the nearest positioned parent. Printing always shows it, because
 *  the audit pack's says what the document is not. */
export function InfoButton({ label, className, children }: { label: string; className?: string; children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const panelId = useId();
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => { if (!wrap.current?.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setOpen(false);
      button.current?.focus();
    };
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);
  return (
    // Tabbing out closes it too, or it would cover what the focus moved to.
    <div ref={wrap} className="shrink-0" onBlur={(e) => { if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget)) setOpen(false); }}>
      <button
        ref={button}
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-label={label}
        aria-expanded={open}
        aria-controls={panelId}
        // A square of the same height as the buttons beside it, with their hover.
        className={cn(
          BUTTON_CHROME, "aspect-square border bg-surface px-0 text-ink print:hidden", open ? "border-ink" : "border-line",
        )}
      >
        <span aria-hidden="true">i</span>
      </button>
      <div
        id={panelId}
        tabIndex={-1}
        className={cn(
          "absolute top-full z-30 mt-2 w-[min(24rem,calc(100vw-2.5rem))] border border-line bg-surface p-4 text-body leading-relaxed text-ink shadow-[0_8px_24px_rgb(0_0_0/0.14)] outline-none text-pretty",
          "print:static print:block print:w-auto print:border-0 print:p-0 print:shadow-none",
          !open && "hidden",
          className,
        )}
      >
        {children}
      </div>
    </div>
  );
}

/** The sidebar icon of the section the open page belongs to; the shell sets it from its own nav list. */
export const PageIconContext = createContext<IconName | null>(null);

/** Sits left of a page title and grows with it. */
export function PageIcon() {
  const name = useContext(PageIconContext);
  return name && <Icon name={name} className="size-[0.9em] shrink-0 text-accent print:hidden" />;
}

/** Standard page header: title, record facts, right-aligned actions, and what the page is for behind an "i".
 *  One h1 voice across the app: hero for workspaces, title
 *  via `compact` for detail views. Use this instead of hand-rolled headers
 *  so typography can't drift page-to-page. */
export function PageHeader({
  title,
  lede,
  info,
  actions,
  compact,
  card,
  className,
}: {
  title: React.ReactNode;
  /** Facts about the record on this page (its tag, age, site). What a page is for goes in `info`. */
  lede?: React.ReactNode;
  /** `true` draws the closed square alone: a loading outline has no text for it yet. */
  info?: string | boolean;
  actions?: React.ReactNode;
  compact?: boolean;
  /** A record page's title, facts and badges sit in a white card of their own. */
  card?: boolean;
  className?: string;
}) {
  return (
    <header className={cn("page-actions flex flex-wrap items-center gap-x-2 gap-y-4", compact && "is-compact", card && "border border-line bg-surface px-4 py-5 sm:px-5", className)}>
      <div className="min-w-0 flex-1">
        <h1 className={cn("display flex items-center text-ink", compact ? "gap-2 text-heading" : "gap-3 text-hero")}>
          <PageIcon />
          <span className="min-w-0 text-balance">{title}</span>
        </h1>
        {lede && <p className={cn("max-w-[34rem] text-muted text-pretty", compact ? "mt-1.5 text-body" : "mt-3 text-subtitle")}>{lede}</p>}
      </div>
      {/* Top right on every page, as on the Copilot. On a phone the actions drop to their own row below. */}
      {info && (
        <div className="relative sm:order-last print:static print:order-last print:w-full">
          {info === true ? (
            <span aria-hidden="true" className={cn(BUTTON_CHROME, "pointer-events-none aspect-square border border-line bg-surface px-0 text-ink")}>i</span>
          ) : (
            <InfoButton label={typeof title === "string" ? `About ${title}` : "About this page"} className="right-0">{info}</InfoButton>
          )}
        </div>
      )}
      {actions && <div className="flex w-full flex-wrap items-center gap-2 sm:w-auto sm:shrink-0">{actions}</div>}
    </header>
  );
}

/** The frame of a screen with nothing to show: a mark, what happened, why, and the way on. */
export function Notice({
  icon,
  danger = false,
  title,
  reason,
  as: Tag = "p",
  headingRef,
  framed = true,
  note,
  className,
  children,
  ...rest
}: Omit<React.ComponentProps<"div">, "title"> & {
  icon: IconName;
  danger?: boolean;
  title: React.ReactNode;
  reason?: React.ReactNode;
  as?: "h1" | "h2" | "p";
  headingRef?: React.Ref<HTMLHeadingElement>;
  /** Off inside a card, which has its own border. */
  framed?: boolean;
  /** A line for whoever is asked to look into it. */
  note?: React.ReactNode;
  /** The buttons. */
  children?: React.ReactNode;
}) {
  return (
    <div
      className={cn("flex flex-col items-center justify-center text-center", framed ? "border border-line bg-surface px-6 py-14 sm:py-16" : "px-4 py-6", className)}
      {...rest}
    >
      <span className={cn("grid shrink-0 place-items-center border border-line bg-surface-2", framed ? "size-12" : "size-10", danger ? "text-danger" : "text-muted")}>
        <Icon name={icon} className={framed ? "size-6" : "size-5"} />
      </span>
      <Tag
        ref={headingRef}
        tabIndex={headingRef ? -1 : undefined}
        className={cn("max-w-md text-balance text-ink outline-none", framed ? "mt-5 font-display text-title font-medium leading-snug" : "mt-3 text-body font-semibold")}
      >
        {title}
      </Tag>
      {reason && <p className={cn("max-w-md text-balance text-muted", framed ? "mt-2 text-body leading-relaxed" : "mt-1 text-caption")}>{reason}</p>}
      {children && <div className={cn("flex flex-wrap justify-center gap-2", framed ? "mt-6" : "mt-4")}>{children}</div>}
      {note && <p className={cn("tabular text-label text-muted", framed ? "mt-6" : "mt-3")}>{note}</p>}
    </div>
  );
}

/** The one Retry: it says so while it works, and waits where asking again has to wait. */
export function RetryButton({ busy = false, disabled, ...props }: Omit<React.ComponentProps<typeof Button>, "children"> & { busy?: boolean }) {
  return (
    <Button disabled={busy || disabled} aria-busy={busy} {...props}>
      <Icon name="arrow-clockwise" className="size-4" />
      {busy ? "Retrying" : "Retry"}
    </Button>
  );
}

/** A read that failed: the one look for it everywhere, with the reason in words and a way to try again.
 *  `page` stands in for the content of a page, `panel` fills a card or a canvas, `row` is a line inside one. */
export function ErrorState({
  title,
  error,
  onRetry,
  busy = false,
  size = "page",
  as,
  headingRef,
  note,
  className,
  children,
  ...rest
}: Omit<React.ComponentProps<typeof Notice>, "icon" | "danger" | "framed" | "reason"> & {
  error?: Error | string;
  onRetry?: () => void;
  busy?: boolean;
  size?: "page" | "panel" | "row";
}) {
  const said = typeof error === "string" ? error : error ? plainError(error) : "";
  const code = / \(HTTP (\d{3})\)$/.exec(said)?.[1];
  const reason = said.replace(/ \(HTTP \d{3}\)$/, "").replace(/([^.!?])$/, "$1.");
  // The server said no to this account, so asking again changes nothing.
  const retry = onRetry && code !== "403" && <RetryButton variant={size === "page" ? "primary" : "ghost"} onClick={onRetry} busy={busy} />;
  const icon = code === "403" ? "lock-simple" : "warning-circle";
  if (size === "row") {
    return (
      <div role="alert" className={cn("flex flex-wrap items-center gap-x-3 gap-y-2.5", className)} {...rest}>
        <Icon name={icon} className="size-5 shrink-0 text-danger" />
        <div className="min-w-0 flex-1 basis-40">
          <p className="text-body font-medium text-ink">{title}</p>
          {reason && <p className="text-caption text-pretty text-muted">{reason}</p>}
        </div>
        {retry}
        {children}
      </div>
    );
  }
  return (
    <Notice
      role="alert"
      icon={icon}
      danger
      title={title}
      as={as}
      headingRef={headingRef}
      reason={reason}
      framed={size === "page"}
      note={note ?? (code && `Error ${code}`)}
      className={className}
      {...rest}
    >
      {(retry || children) && <>{retry}{children}</>}
    </Notice>
  );
}

/** A record that does not exist, or that this account cannot see: one look and one sentence on every detail
 *  page (`No event matches "X".`). `as="h1"` where the page has no header of its own, so it still has a heading. */
export function NotFoundState({
  what,
  id,
  back,
  as = "h2",
}: {
  what: string;
  id: string;
  back: { label: string; href: string };
  as?: "h1" | "h2";
}) {
  return (
    <Notice
      as={as}
      icon="magnifying-glass"
      title={<>No {what} matches &ldquo;{id}&rdquo;.</>}
      reason="It may have been removed, or your account cannot see it."
    >
      <ButtonLink href={back.href} variant="primary">
        {back.label}<LinkArrow />
      </ButtonLink>
    </Notice>
  );
}

/** Message + optional CTA for empty list / no results states. */
export function EmptyState({
  message,
  action,
}: {
  message: React.ReactNode;
  // href renders a Link (works in server components); onClick renders a button
  action?: { label: string; onClick: () => void } | { label: string; href: string };
}) {
  return (
    <div className="flex flex-col items-center gap-4 border border-line bg-surface px-6 py-12 text-center">
      <p className="max-w-md font-display text-title font-medium leading-snug text-pretty text-ink">{message}</p>
      {action && ("href" in action ? (
        <ButtonLink href={action.href} variant="primary">
          {action.label}<LinkArrow />
        </ButtonLink>
      ) : (
        <Button variant="ghost" onClick={action.onClick}>
          {action.label}
        </Button>
      ))}
    </div>
  );
}
