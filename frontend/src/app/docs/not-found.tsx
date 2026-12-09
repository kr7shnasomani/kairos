import Link from "next/link";

// A /docs address with no published document: stays in the docs frame and points back into it,
// rather than the root 404's way into the workspace a public reader cannot open.
export default function DocsNotFound() {
  return (
    <div className="mx-auto max-w-3xl">
      <p className="text-[13px] font-semibold text-(--lp-muted)">404</p>
      <h1 className="mt-2 text-[40px] text-(--lp-ink) sm:text-[48px]">Page not found</h1>
      <p className="mt-5 text-[17px] leading-7 text-(--lp-muted)">
        No document is published at this address. It may have moved, or the link may be out of date.
      </p>
      <Link href="/docs" className="mt-8 inline-flex min-h-11 items-center bg-(--lp-accent-strong) px-5 text-[14px] font-medium text-white">
        All documentation
      </Link>
    </div>
  );
}
