import { Skeleton } from "@/components/skeleton";

// The inbox's own shape while it loads: square priority tables, the first two open (critical and
// high) and the rest collapsed to their bar, so nothing jumps when the briefs arrive.
const OPEN_ROWS = [3, 2];
const COLLAPSED = 2;

function Bar() {
  return (
    <div className="flex min-h-[3.25rem] items-center gap-2.5 border-b border-line bg-surface px-3">
      <Skeleton className="h-5 w-20" />
      <Skeleton className="h-3.5 w-16" />
    </div>
  );
}

export default function Loading() {
  return (
    <div role="status" className="mx-auto max-w-[1400px]" aria-busy="true" aria-label="Loading">
      <Skeleton className="h-7 w-48 sm:h-10" />
      <Skeleton className="mt-4 h-4 w-full max-w-[34rem]" />
      <Skeleton className="mt-2 h-4 w-2/3 max-w-[46ch]" />
      <div className="mt-6 flex items-center justify-between gap-3">
        <Skeleton className="h-8 w-72" />
        <Skeleton className="hidden h-6 w-28 md:block" />
      </div>
      <div className="mt-4 flex flex-col gap-4" aria-hidden="true">
        {OPEN_ROWS.map((rows, i) => (
          <div key={i} className="border border-line">
            <Bar />
            {Array.from({ length: rows }).map((_, r) => (
              <div key={r} className="flex gap-3 border-b border-line/60 bg-surface px-3 py-3.5 last:border-0">
                <Skeleton className="hidden h-3.5 w-28 md:block" />
                <Skeleton className="h-3.5 flex-1" />
                <Skeleton className="hidden h-3.5 w-40 sm:block" />
                <Skeleton className="h-3.5 w-12" />
              </div>
            ))}
          </div>
        ))}
        {Array.from({ length: COLLAPSED }).map((_, i) => (
          <div key={i} className="border border-line [&>div]:border-b-0">
            <Bar />
          </div>
        ))}
      </div>
    </div>
  );
}
