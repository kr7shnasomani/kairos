"use client";

import { useSyncExternalStore } from "react";

function subscribe(onChange: () => void) {
  window.addEventListener("online", onChange);
  window.addEventListener("offline", onChange);
  return () => {
    window.removeEventListener("online", onChange);
    window.removeEventListener("offline", onChange);
  };
}

/** False once the browser says there is no network. True is no promise: a weak signal still counts as one. */
export const useOnline = () => useSyncExternalStore(subscribe, () => navigator.onLine, () => true);
