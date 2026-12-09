import type { Metadata } from "next";

// The page is a client component, which cannot export metadata, and an inline <title> there
// lost to the root layout's, so the tab read "Kairos".
export const metadata: Metadata = { title: "Kairos: Sign in" };

export default function LoginLayout({ children }: { children: React.ReactNode }) {
  return children;
}
