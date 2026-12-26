"use client";

import { ViewTransition } from "react";

/** A record page's outline (`loading.tsx`) and the page the server sends after it: under one name, so the first
 *  dissolves into the second. Pages that read in the browser get the same from `useFetch`. */
export function Reveal({ children }: { children: React.ReactNode }) {
  return <ViewTransition name="record" share="page" default="none">{children}</ViewTransition>;
}
