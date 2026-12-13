import type { NextConfig } from "next";

// The browser talks to the API (NEXT_PUBLIC_API_URL, baked in at build) and, when big files upload straight
// to storage, to Supabase (NEXT_PUBLIC_SUPABASE_URL).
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
 *  Supabase (when set), YouTube's cookie-less embed and self-hosted fonts are reachable. */
export function contentSecurityPolicy(apiUrl: string | undefined, dev = false, supabaseUrl?: string): string {
  const storage = origin(supabaseUrl);
  return [
    "default-src 'self'",
    `script-src 'self' 'unsafe-inline'${dev ? " 'unsafe-eval'" : ""}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    "media-src 'self' blob:",
    `connect-src 'self' ${origin(apiUrl) ?? "http://localhost:8000"}${storage ? ` ${storage}` : ""}`,
    "frame-src https://www.youtube-nocookie.com",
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
    return [
      {
        source: "/:path*",
        headers: [
          {
            key: "Content-Security-Policy",
            value: contentSecurityPolicy(
              process.env.NEXT_PUBLIC_API_URL,
              process.env.NODE_ENV !== "production",
              process.env.NEXT_PUBLIC_SUPABASE_URL,
            ),
          },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          // Voice notes need the microphone on this origin only; nothing else is used.
          { key: "Permissions-Policy", value: "camera=(), microphone=(self), geolocation=(), payment=(), usb=()" },
        ],
      },
    ];
  },
};

export default nextConfig;
