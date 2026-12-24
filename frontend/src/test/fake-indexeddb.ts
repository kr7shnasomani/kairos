/** The smallest IndexedDB that lib/idb.ts and lib/voice-notes.ts use. jsdom has none. `rows` is what is on the device. */
export function fakeIndexedDB<Row extends { id: number }>(rows: Row[] = []) {
  let next = 1 + Math.max(0, ...rows.map((r) => r.id));
  type Request = { result?: unknown; onsuccess?: () => void };
  const store = (pending: { work: () => unknown; request: Request }[]) => {
    const ask = (work: () => unknown) => {
      const request: Request = {};
      pending.push({ work, request });
      return request;
    };
    const at = (id: number) => rows.findIndex((r) => r.id === id);
    return {
      add: (row: Omit<Row, "id">) => ask(() => { rows.push({ ...row, id: next } as Row); return next++; }),
      put: (row: Row) => ask(() => { rows[at(row.id)] = row; return row.id; }),
      get: (id: number) => ask(() => rows[at(id)]),
      getAll: () => ask(() => [...rows]),
      count: () => ask(() => rows.length),
      delete: (id: number) => ask(() => { if (at(id) >= 0) rows.splice(at(id), 1); }),
    };
  };
  const open = () => {
    const pending: { work: () => unknown; request: Request }[] = [];
    const db = {
      close() {},
      createObjectStore() {},
      transaction: () => {
        const tx: { oncomplete?: () => void; objectStore?: () => unknown } = { objectStore: () => store(pending) };
        queueMicrotask(() => {
          // A request made inside `onsuccess` joins the same transaction, as in a browser.
          for (let p = pending.shift(); p; p = pending.shift()) { p.request.result = p.work(); p.request.onsuccess?.(); }
          tx.oncomplete?.();
        });
        return tx;
      },
    };
    const request: Request = { result: db };
    queueMicrotask(() => request.onsuccess?.());
    return request;
  };
  return { rows, indexedDB: { open } };
}

/** Web Locks for one name at a time, which jsdom lacks: each request waits for the one before it. */
export function fakeLocks() {
  const last = new Map<string, Promise<unknown>>();
  return {
    request: <T>(name: string, work: () => Promise<T>) => {
      const run = (last.get(name) ?? Promise.resolve()).then(work, work);
      last.set(name, run);
      return run;
    },
  };
}
