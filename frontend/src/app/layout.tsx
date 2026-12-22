import { SITE_URL } from "@/lib/site";
import type { Metadata } from "next";
import { Geist_Mono, Noto_Sans_Devanagari } from "next/font/google";
import "./globals.css";
import { CanvasTokensProvider } from "@/lib/canvas-tokens";
import { dmSans, instrumentSans } from "./landing-fonts";

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

// Multi-script fallback for Hindi/Hinglish/Devanagari content (Layer 3)
const notoDevanagari = Noto_Sans_Devanagari({
  variable: "--font-noto-devanagari",
  subsets: ["devanagari"],
  weight: ["400", "500", "600"],
});

const DESCRIPTION =
  "Plant knowledge with its source: answers, briefs and root-cause packs that cite the document behind every claim, and refuse safety-critical questions the evidence cannot back.";

const SHARE_TITLE = "Kairos: plant knowledge with its source";

export const metadata: Metadata = {
  // Link previews (LinkedIn, Slack, email) showed no title context or summary.
  metadataBase: new URL(SITE_URL),
  title: "Kairos",
  description: DESCRIPTION,
  // The share image is app/opengraph-image.tsx, a 1200x630 card; the 192 px logo read as a stamp.
  openGraph: { type: "website", siteName: "Kairos", title: SHARE_TITLE, description: DESCRIPTION },
  twitter: { card: "summary_large_image", title: SHARE_TITLE, description: DESCRIPTION },
  icons: { icon: "/logo.png", apple: "/logo.png" },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="en"
      data-theme="light"
      className={`${dmSans.variable} ${instrumentSans.variable} ${geistMono.variable} ${notoDevanagari.variable} h-full`}
      suppressHydrationWarning
    >
      <head>
        {/* Blocking on purpose: it sets data-theme before first paint, so the wrong palette never flashes. */}
        {/* eslint-disable-next-line @next/next/no-sync-scripts */}
        <script src="/theme-init.js" />
      </head>
      <body className="min-h-full">
        <CanvasTokensProvider>{children}</CanvasTokensProvider>
      </body>
    </html>
  );
}
