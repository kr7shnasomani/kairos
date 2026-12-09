import type { MetadataRoute } from "next";
import { listDocs } from "@/lib/docs";
import { SITE_URL as SITE } from "@/lib/site";

/** The public pages: the landing, sign-in and the published documentation. */
export default function sitemap(): MetadataRoute.Sitemap {
  return [
    { url: `${SITE}/` },
    { url: `${SITE}/login` },
    { url: `${SITE}/docs` },
    ...listDocs().map((d) => ({ url: `${SITE}/docs/${d.slug}` })),
  ];
}
