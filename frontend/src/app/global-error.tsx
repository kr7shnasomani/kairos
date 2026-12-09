"use client";

import { useEffect } from "react";
import { Button } from "@/components/ui";
import "./globals.css";

// Custom global-error boundary. Next 16.2.10's *default* `_global-error` page fails
// to prerender (`TypeError: Cannot read properties of null (reading 'useContext')`),
// breaking `next build`. Providing our own overrides that default. global-error
// replaces the root layout, so it renders its own <html>/<body> and imports the
// stylesheet itself; no providers or context-dependent components exist at this level.
export default function GlobalError({
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  // The root layout's pre-paint theme script is gone with it: apply the saved theme here.
  useEffect(() => {
    try {
      if (localStorage.getItem("kairos-theme") === "dark") document.documentElement.setAttribute("data-theme", "dark");
    } catch { /* storage disabled */ }
  }, []);

  return (
    <html lang="en">
      <body className="bg-canvas font-sans text-ink">
        <title>Something Went Wrong | Kairos</title>
        <main id="main" className="grid min-h-dvh place-items-center px-5">
          <div className="w-full max-w-sm text-center">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src="/logo.png" alt="Kairos" width={48} height={48} className="mx-auto size-12 rounded-xl object-cover" />
            <h1 className="mt-5 text-display font-semibold">Something Went Wrong</h1>
            <p className="mt-1.5 text-body leading-relaxed text-muted">
              Kairos hit an error it could not recover from. Retry, or reload the page.
            </p>
            <Button variant="primary" onClick={reset} className="mt-6">Retry</Button>
          </div>
        </main>
      </body>
    </html>
  );
}
