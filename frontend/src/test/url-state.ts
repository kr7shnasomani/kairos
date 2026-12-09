import { useSyncExternalStore } from "react";

/** A tiny stand-in for the App Router's URL, for pages that keep filters in the query string:
 *  `router.replace` updates it and every `useSearchParams` reader re-renders, as in the browser.
 *  Use as `vi.mock("next/navigation", () => urlState.navigation("/path"))` and reset in afterEach. */
let qs = "";
const subs = new Set<() => void>();
const subscribe = (f: () => void) => {
  subs.add(f);
  return () => subs.delete(f);
};

export const urlState = {
  set(next: string) {
    qs = next;
    subs.forEach((f) => f());
  },
  get: () => qs,
  navigation(pathname: string) {
    const replace = (url: string) => urlState.set(url.includes("?") ? url.slice(url.indexOf("?") + 1) : "");
    return {
      usePathname: () => pathname,
      useSearchParams: () => new URLSearchParams(useSyncExternalStore(subscribe, () => qs)),
      useRouter: () => ({ replace, push: replace }),
    };
  },
};
