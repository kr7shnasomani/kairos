"use client";

import { useState } from "react";
import { Icon } from "@/components/icon";

/**
 * Demo player. A facade, not a bare iframe: the poster is the page's own media
 * panel, so YouTube is contacted only once someone presses play. That keeps the
 * third-party script (and its cookies) off first load, which is the difference
 * between a fast landing page and a slow one. `youtube-nocookie` on top.
 */
export function DemoPlayer({ videoId }: { videoId: string }) {
  const [playing, setPlaying] = useState(false);
  return (
    <div className="lp-card lp-media lp-dither relative mt-10 border border-transparent p-3 sm:p-6">
      <div className="relative aspect-video overflow-hidden border border-white/20">
        {playing ? (
          <iframe
            className="absolute inset-0 size-full"
            src={`https://www.youtube-nocookie.com/embed/${videoId}?autoplay=1&rel=0&modestbranding=1`}
            title="Kairos demo"
            allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
            allowFullScreen
          />
        ) : (
          <button
            type="button"
            onClick={() => setPlaying(true)}
            aria-label="Play the Kairos demo"
            className="group absolute inset-0 grid place-items-center"
          >
            <span className="grid size-16 place-items-center bg-(--lp-accent-strong) text-white transition-transform duration-150 ease-out group-hover:scale-105 group-active:scale-95 sm:size-20">
              <Icon name="play-fill" size={28} />
            </span>
            <span className="absolute bottom-4 left-4 text-[12px] uppercase tracking-[0.08em] text-white/80 sm:bottom-6 sm:left-6">
              Play the demo
            </span>
          </button>
        )}
      </div>
    </div>
  );
}
