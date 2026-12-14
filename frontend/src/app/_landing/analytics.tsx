"use client";

// Counts visits to the landing page with Google Analytics, when the build was given NEXT_PUBLIC_GA_ID.
import { useEffect } from "react";

// The EEA, the UK and Switzerland, where a counting cookie needs a yes first. Google sets no cookie
// there, so the page needs no cookie notice; those visits are missing from the visitor numbers.
const NO_COOKIE_REGIONS = [
  "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IE", "IT", "LV", "LT", "LU",
  "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE", "IS", "LI", "NO", "GB", "CH",
];

export function Analytics({ id }: { id: string }) {
  useEffect(() => {
    const w = window as unknown as Record<string, unknown> & { dataLayer?: unknown[] };
    w[`ga-disable-${id}`] = false;
    if (!w.dataLayer) {
      w.dataLayer = [];
      // Google's script reads the `arguments` object itself; an array is ignored.
      // eslint-disable-next-line prefer-rest-params
      const gtag: (...args: unknown[]) => void = function () { w.dataLayer!.push(arguments); };
      const noAds = { ad_storage: "denied", ad_user_data: "denied", ad_personalization: "denied" };
      // Consent has to come before "config".
      gtag("consent", "default", { ...noAds, analytics_storage: "granted" });
      gtag("consent", "default", { ...noAds, analytics_storage: "denied", region: NO_COOKIE_REGIONS });
      gtag("js", new Date());
      gtag("config", id, { allow_google_signals: false, allow_ad_personalization_signals: false });
      const script = document.createElement("script");
      script.async = true;
      script.src = `https://www.googletagmanager.com/gtag/js?id=${id}`;
      document.head.append(script);
    }
    // Leaving the landing page inside the site keeps the script in memory: no other page may be counted.
    return () => { w[`ga-disable-${id}`] = true; };
  }, [id]);
  return null;
}
