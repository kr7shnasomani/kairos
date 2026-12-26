/** What a page last showed, kept in this tab's memory, so opening it again shows that at once while a fresh
 *  read runs (`useFetch`). Never on disk, never past five minutes, and dropped by every write and at sign-out:
 *  a queue must not show an item its user has just decided. */
const MAX_AGE_MS = 5 * 60_000;
const MAX_ENTRIES = 60;
const kept = new Map<string, { at: number; data: unknown }>();
let writes = 0;

export function recall<T>(key: string | undefined): T | undefined {
  const entry = key === undefined ? undefined : kept.get(key);
  return entry && Date.now() - entry.at < MAX_AGE_MS ? (entry.data as T) : undefined;
}

/** Starts a read. The answer is kept only if nothing was written meanwhile: it may predate the write. */
export function startRead(key: string | undefined): (data: unknown) => void {
  const before = writes;
  return (data) => {
    if (key === undefined || before !== writes) return;
    kept.delete(key);
    kept.set(key, { at: Date.now(), data });
    if (kept.size > MAX_ENTRIES) kept.delete(kept.keys().next().value!);
  };
}

export function forget(key?: string): void {
  if (key !== undefined) return void kept.delete(key);
  writes++;
  kept.clear();
}
