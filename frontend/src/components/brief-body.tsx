import { cn } from "@/lib/utils";

/** A brief's text. The engine writes plain lines, with a blank line before each section, a heading that ends in a
 *  colon and "•" before each item; this draws them as headings and lists. Any other text is shown as written. */
export function BriefBody({ body }: { body: string }) {
  return (
    <div data-testid="brief-body" className="space-y-5 border border-line bg-surface p-4 text-body leading-relaxed text-ink [overflow-wrap:anywhere] sm:p-5">
      {body.trim().split(/\n[ \t]*\n/).map((block, i) => {
        const [first, ...rest] = block.split("\n");
        if (!rest.length || !first.trimEnd().endsWith(":")) return <p key={i} className="whitespace-pre-line">{block}</p>;
        const caution = first.startsWith("⚠");
        const said = rest.filter((l) => !l.trimStart().startsWith("•"));
        const items = rest.filter((l) => l.trimStart().startsWith("•"));
        return (
          <section key={i}>
            <h2 className={cn("font-semibold", caution && "text-caution")}>{first.replace(/^⚠\s*/, "").replace(/:\s*$/, "")}</h2>
            {said.map((l) => <p key={l} className="mt-1 text-muted">{l.trim()}</p>)}
            {items.length > 0 && (
              <ul className="mt-2 space-y-1.5">
                {items.map((l, n) => (
                  <li key={n} className="flex gap-2">
                    <span className={cn("mt-2 size-1.5 shrink-0", caution ? "bg-caution" : "bg-muted")} aria-hidden="true" />
                    <span className="min-w-0">{l.replace(/^\s*•\s*/, "")}</span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        );
      })}
    </div>
  );
}
