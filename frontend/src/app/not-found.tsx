import type { Metadata } from "next";
import { ButtonLink, Notice } from "@/components/ui";

export const metadata: Metadata = { title: "Page Not Found | Kairos" };

// An unknown URL outside the workspace (or a public visitor's typo). Inside the shell, notFound()
// renders (app)/not-found.tsx instead, so this page owns its <main>.
export default function NotFound() {
  return (
    <main id="main" className="grid min-h-dvh place-items-center px-5">
      <div className="w-full max-w-lg py-10">
        {/* Plain <img>, not next/image — the root not-found renders inside the
            _global-error boundary at build time, where <Image>'s config context is null. */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src="/logo.png" alt="Kairos" width={40} height={40} className="mx-auto mb-6 size-10 object-cover" />
        <Notice as="h1" icon="magnifying-glass" title="Page Not Found" reason="Nothing is published at this address. The link may be out of date." note="Error 404">
          {/* The shell sends each role to the home it is allowed (field workers to their briefs). */}
          <ButtonLink href="/overview" variant="primary">Open the workspace</ButtonLink>
          <ButtonLink href="/">Kairos home</ButtonLink>
        </Notice>
      </div>
    </main>
  );
}
