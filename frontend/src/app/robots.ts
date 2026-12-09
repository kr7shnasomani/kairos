import type { MetadataRoute } from "next";
import { SITE_URL as SITE } from "@/lib/site";

/** The landing page, sign-in and public docs are indexable; the signed-in workspace is not. */
export default function robots(): MetadataRoute.Robots {
  return {
    rules: { userAgent: "*", allow: ["/", "/docs", "/login"], disallow: ["/overview", "/briefs", "/copilot", "/assets", "/documents", "/governance", "/compliance", "/rca", "/graph", "/events", "/audit", "/projects", "/offboarding", "/system-health", "/settings", "/field"] },
    sitemap: `${SITE}/sitemap.xml`,
  };
}
