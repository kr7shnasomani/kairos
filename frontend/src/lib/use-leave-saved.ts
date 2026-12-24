import { useRouter } from "next/navigation";
import { useEffect } from "react";

const LEFT_AT = "kairos-left-saved-at";
const CHECK_EVERY_MS = 15_000;
const NOT_AGAIN_FOR_MS = 60_000;

/** Whether this tab may leave now: a weak signal can answer the check below and still lose the page.
 *  `abs`, for a device whose clock was set back since. */
function mayLeave(): boolean {
  try { return Math.abs(Date.now() - Number(sessionStorage.getItem(LEFT_AT) ?? 0)) >= NOT_AGAIN_FOR_MS; } catch { return true; /* storage disabled */ }
}

/** The page of a saved copy got a live answer: open the real page, where things can be signed, once the website
 *  answers too. The API can answer while the website does not, and leaving then came straight back here, over and
 *  over. Until then the page keeps showing what it has. */
export function useLeaveSaved(reached: boolean, livePath: string): void {
  const router = useRouter();
  useEffect(() => {
    if (!reached) return;
    let timer: ReturnType<typeof setTimeout>;
    let gone = false;
    const check = async () => {
      // HEAD: public/sw.js answers only GET, so this always asks the website itself.
      const up = mayLeave() && await fetch(livePath, { method: "HEAD", cache: "no-store", signal: AbortSignal.timeout(8000) }).then((r) => r.ok, () => false);
      if (gone) return;
      if (!up) { timer = setTimeout(check, CHECK_EVERY_MS); return; }
      try { sessionStorage.setItem(LEFT_AT, String(Date.now())); } catch { /* storage disabled */ }
      router.replace(livePath);
    };
    void check();
    return () => { gone = true; clearTimeout(timer); };
  }, [reached, livePath, router]);
}
