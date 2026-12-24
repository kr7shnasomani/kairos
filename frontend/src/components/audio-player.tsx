"use client";

// Plays a recording. The browser's own controls look different in every browser and, for a recording made in
// the browser, show no length: such a file does not say how long it is.
import { useEffect, useRef, useState, type CSSProperties } from "react";
import { Icon } from "@/components/icon";

export const clock = (seconds: number) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;

export function AudioPlayer({ audio, label }: { audio: Blob; /** What it plays, for a screen reader. */ label: string }) {
  const player = useRef<HTMLAudioElement>(null);
  const measuring = useRef(false);
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const [length, setLength] = useState(0); // 0 until it is known
  const [broken, setBroken] = useState(false);

  useEffect(() => {
    const url = URL.createObjectURL(audio);
    // Always a blob: URL. Anything else must never reach the audio element.
    if (player.current && url.startsWith("blob:")) player.current.src = url;
    return () => URL.revokeObjectURL(url);
  }, [audio]);

  // `timeupdate` comes four times a second, which made the bar of a short note jump.
  useEffect(() => {
    if (!playing) return;
    let frame = requestAnimationFrame(function follow() {
      if (player.current) setTime(player.current.currentTime);
      frame = requestAnimationFrame(follow);
    });
    return () => cancelAnimationFrame(frame);
  }, [playing]);

  function measure(el: HTMLAudioElement) {
    // Length not in the file: going past the end makes the browser work it out, and this runs again.
    if (el.duration === Infinity) {
      measuring.current = true;
      el.currentTime = 1e9;
    } else if (el.duration) {
      setLength(el.duration);
      // Back to the start even if Play was pressed meanwhile, or it would play from the end: nothing.
      if (measuring.current) el.currentTime = 0;
      measuring.current = false;
    }
  }

  function toggle() {
    const el = player.current;
    if (!el) return;
    if (playing) return el.pause();
    for (const other of document.querySelectorAll("audio")) if (other !== el) other.pause();
    void el.play().catch(() => {}); // a file it cannot play reports itself through onError
  }

  return (
    <div role="group" aria-label={label} className="flex min-h-11 w-full items-center border border-line bg-surface">
      <audio
        ref={player}
        preload="metadata"
        onDurationChange={(e) => measure(e.currentTarget)}
        onPlay={() => setPlaying(true)}
        onPause={(e) => { setPlaying(false); setTime(e.currentTarget.currentTime); }}
        onError={() => { setPlaying(false); setBroken(true); }}
      />
      {broken ? (
        <p className="px-3 py-2 text-caption text-muted">This browser cannot play the recording. It can still be sent.</p>
      ) : (
        <>
          <button
            type="button"
            onClick={toggle}
            aria-label={playing ? "Pause" : "Play"}
            className="fill-hover grid size-11 shrink-0 place-items-center border-r border-line text-ink focus-visible:outline-2 focus-visible:outline-accent"
          >
            <Icon name={playing ? "pause-fill" : "play-fill"} />
          </button>
          <input
            type="range"
            min={0}
            max={length}
            step="any"
            value={time}
            disabled={!length}
            onChange={(e) => {
              const to = Number(e.target.value);
              setTime(to);
              if (player.current) player.current.currentTime = to;
            }}
            aria-label="Position"
            aria-valuetext={`${clock(time)} of ${clock(length)}`}
            className="seek mx-3 h-11 min-w-0 flex-1"
            style={{ "--at": `${length ? (time / length) * 100 : 0}%` } as CSSProperties}
          />
          <span className="tabular shrink-0 pr-3 text-caption text-muted">
            {clock(time)}{length > 0 && ` / ${clock(length)}`}
          </span>
        </>
      )}
    </div>
  );
}
