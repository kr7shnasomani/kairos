import type { NextConfig } from "next";

// The browser talks to the API (NEXT_PUBLIC_API_URL, baked in at build) and, when big files upload straight
// to storage, to that storage (NEXT_PUBLIC_STORAGE_URL).
function origin(url: string | undefined): string | null {
  try {
    return new URL(url ?? "").origin;
  } catch {
    return null;
  }
}

/** Content-Security-Policy. `script-src` keeps 'unsafe-inline' on purpose: Next 16 emits inline
 *  bootstrap and RSC-payload scripts on every page, so a hash cannot cover them, and a nonce would
 *  need per-request rendering, which turns the static landing page and every cached shell dynamic.
 *  The rest is tight: no plugins, no foreign frames, no off-site form posts, and only the API,
 *  file storage (when set; its files are previewed in a frame), YouTube's cookie-less embed and self-hosted fonts are reachable. Google
 *  Analytics is let in on the landing page alone (`analytics`), never where a user is signed in. */
export function contentSecurityPolicy(apiUrl: string | undefined, dev = false, storageUrl?: string, analytics = false): string {
  // A local run rarely sets the storage address, so any bucket will do there.
  const storage = origin(storageUrl) ?? (dev ? "https://*.amazonaws.com" : null);
  return [
    "default-src 'self'",
    `script-src 'self' 'unsafe-inline'${dev ? " 'unsafe-eval'" : ""}${analytics ? " https://www.googletagmanager.com" : ""}`,
    "style-src 'self' 'unsafe-inline'",
    `img-src 'self' data: blob:${storage ? ` ${storage}` : ""}${analytics ? " https://www.googletagmanager.com https://*.google-analytics.com" : ""}`,
    "font-src 'self' data:",
    "media-src 'self' blob:",
    `connect-src 'self' ${origin(apiUrl) ?? "http://localhost:8000"}${storage ? ` ${storage}` : ""}${
      analytics ? " https://www.googletagmanager.com https://*.google-analytics.com https://*.analytics.google.com" : ""
    }`,
    `frame-src https://www.youtube-nocookie.com${storage ? ` ${storage}` : ""}`,
    "worker-src 'self'",
    "manifest-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");
}

const nextConfig: NextConfig = {
  // Emit a self-contained production server (.next/standalone/server.js)
  // for a minimal, non-root Docker runtime image. No effect on `next dev`.
  output: "standalone",

  // The dev-tools overlay defaults to a Next.js logo pinned bottom-left, which
  // lands inside every screenshot tools/capture_landing_shots.sh takes for the
  // landing page. Dev-only overlay, so this has no effect on the production build.
  devIndicators: false,

  // The overview used to live at /management; old bookmarks and links keep working.
  async redirects() {
    return [{ source: "/management/:path*", destination: "/overview/:path*", permanent: true }];
  },

  async headers() {
    const csp = (analytics: boolean) => ({
      key: "Content-Security-Policy",
      value: contentSecurityPolicy(
        process.env.NEXT_PUBLIC_API_URL,
        process.env.NODE_ENV !== "production",
        process.env.NEXT_PUBLIC_STORAGE_URL,
        analytics,
      ),
    });
    return [
      {
        source: "/:path*",
        headers: [
          csp(false),
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          // Voice notes need the microphone on this origin only; nothing else is used.
          { key: "Permissions-Policy", value: "camera=(), microphone=(self), geolocation=(), payment=(), usb=()" },
        ],
      },
      // The last rule that matches a page wins.
      ...(process.env.NEXT_PUBLIC_GA_ID ? [{ source: "/", headers: [csp(true)] }] : []),
    ];
  },
};

export default nextConfig;
