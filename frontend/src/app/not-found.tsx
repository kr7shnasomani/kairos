import type { Metadata } from "next";
import { ButtonLink } from "@/components/ui";

export const metadata: Metadata = { title: "Page Not Found | Kairos" };

// An unknown URL outside the workspace (or a public visitor's typo). Inside the shell, notFound()
// renders (app)/not-found.tsx instead, so this page owns its <main>.
export default function NotFound() {
  return (
    <main id="main" className="grid min-h-dvh place-items-center px-5">
      <div className="w-full max-w-sm text-center">
        {/* Plain <img>, not next/image — the root not-found renders inside the
            _global-error boundary at build time, where <Image>'s config context is null. */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src="/logo.png" alt="Kairos" width={48} height={48} className="mx-auto size-12 rounded-xl object-cover" />
        <p className="tabular mt-5 text-body font-semibold text-muted">404</p>
        <h1 className="mt-1 text-display font-semibold">Page Not Found</h1>
        <p className="mt-1.5 text-body leading-relaxed text-muted">
          Nothing is published at this address. The link may be out of date.
        </p>
        <div className="mt-6 flex flex-wrap justify-center gap-2">
          {/* The shell sends each role to the home it is allowed (field workers to their briefs). */}
          <ButtonLink href="/overview" variant="primary">Open the workspace</ButtonLink>
          <ButtonLink href="/">Kairos home</ButtonLink>
        </div>
      </div>
    </main>
  );
}
