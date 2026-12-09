import type { Metadata } from "next";
import Link from "next/link";
import { groupedDocs } from "@/lib/docs";
import { DocsNav } from "./_components/docs-nav";

const DESCRIPTION = "How Kairos is built: its architecture, API, data stores, tests and benchmarks.";

export const metadata: Metadata = {
  title: "Kairos documentation",
  description: DESCRIPTION,
  alternates: { canonical: "/docs" },
  openGraph: { type: "website", siteName: "Kairos", title: "Kairos documentation", description: DESCRIPTION, url: "/docs", images: ["/logo.png"] },
};

export default function DocsLayout({ children }: { children: React.ReactNode }) {
  const groups = groupedDocs().map(({ group, docs }) => ({ group, docs: docs.map((d) => ({ slug: d.slug, label: d.label })) }));
  return (
    <div className="landing min-h-dvh">
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-50 focus:bg-(--lp-ink) focus:px-3 focus:py-2 focus:text-white">
        Skip to content
      </a>
      <header className="sticky top-0 z-30 border-b border-(--lp-line) bg-(--lp-band)">
        <nav aria-label="Site" className="lp-frame flex h-[49px] items-stretch">
          <Link href="/" aria-label="Kairos home" className="flex items-center gap-2.5 border-r border-(--lp-line) px-4 sm:px-5">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src="/logo.png" alt="" width={24} height={24} className="object-cover" />
            <span className="lp-display text-[18px] text-(--lp-ink)">Kairos</span>
          </Link>
          <Link href="/docs" className="hidden items-center border-r border-(--lp-line) px-4 text-[13px] font-medium text-(--lp-ink) sm:flex sm:px-5">
            Documentation
          </Link>
          <div className="ml-auto flex items-stretch">
            <Link
              href="/login"
              className="flex items-center gap-2 whitespace-nowrap border-l border-(--lp-line) bg-(--lp-accent-strong) px-4 text-[14px] font-medium text-white transition-transform duration-150 ease-out active:scale-[0.98] sm:px-7"
            >
              Open workspace <span aria-hidden="true">›</span>
            </Link>
          </div>
        </nav>
      </header>
      <div className="lp-frame lg:grid lg:grid-cols-[260px_minmax(0,1fr)]">
        <aside className="border-b border-(--lp-line) lg:sticky lg:top-[49px] lg:h-[calc(100dvh-49px)] lg:self-start lg:overflow-y-auto lg:border-b-0 lg:border-r">
          <DocsNav groups={groups} />
        </aside>
        <main id="main" className="min-w-0 px-5 py-10 sm:px-10 lg:py-14">{children}</main>
      </div>
    </div>
  );
}
