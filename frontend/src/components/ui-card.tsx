import { cn } from "@/lib/utils";

// Card family — the shared surface primitive (replaces the copy-pasted
// `rounded-xl border border-line bg-surface p-5` chrome). Plain divs, no
// client hooks, so it composes into server and client components alike.

export function Card({
  interactive = false,
  className,
  children,
}: {
  /** The orange hover of a clickable card (pair with an onClick/Link wrapper). */
  interactive?: boolean;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <div
      className={cn(
        "border border-line bg-surface",
        interactive && "lp-cell cursor-pointer",
        className,
      )}
    >
      {children}
    </div>
  );
}

/** `className` REPLACES the default padding: `cn` joins classes without merging, so a caller's
 *  `p-4` used to lose to the default `pb-0` and the description sat on the header's border. */
export function CardHeader({ className, children }: { className?: string; children: React.ReactNode }) {
  return <div className={className ?? "p-5 pb-0"}>{children}</div>;
}

export function CardTitle({ className, children }: { className?: string; children: React.ReactNode }) {
  return <h3 className={cn("text-body font-semibold text-ink", className)}>{children}</h3>;
}

/** The small heading of a section card, also used in a table's `toolbar`. */
export function PanelTitle({ children }: { children: React.ReactNode }) {
  return <h2 className="text-xs font-bold uppercase tracking-[0.1em] text-muted">{children}</h2>;
}

/** A page section with a heading: the heading, its text and its content share one white card, because
 *  text never sits on the page grey. Content brings its own padding, so tables and rows reach the edges. */
export function Panel({
  title,
  sub,
  aside,
  className,
  children,
  ...rest
}: Omit<React.ComponentProps<"section">, "title"> & { title: React.ReactNode; sub?: React.ReactNode; aside?: React.ReactNode }) {
  return (
    <section className={cn("min-w-0 border border-line bg-surface", className)} {...rest}>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-line px-4 py-3.5 sm:px-5">
        <div className="min-w-0">
          <PanelTitle>{title}</PanelTitle>
          {sub && <p className="mt-1 text-caption text-pretty text-muted">{sub}</p>}
        </div>
        {aside}
      </div>
      {children}
    </section>
  );
}

export function CardDescription({ className, children }: { className?: string; children: React.ReactNode }) {
  return <p className={cn("mt-0.5 text-caption text-muted", className)}>{children}</p>;
}

