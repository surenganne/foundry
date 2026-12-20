import { beforeAll } from "vitest";

// Node 25+ defines a global `localStorage` that is undefined unless started with
// --localstorage-file, and jsdom will not overwrite an existing global. Install an
// in-memory Storage so jsdom tests behave the same on Node 22 (CI) and newer.
if (typeof window !== "undefined" && !window.localStorage) {
  const data = new Map<string, string>();
  const storage = {
    get length() {
      return data.size;
    },
    clear: () => data.clear(),
    getItem: (key: string) => data.get(key) ?? null,
    key: (index: number) => [...data.keys()][index] ?? null,
    removeItem: (key: string) => void data.delete(key),
    setItem: (key: string, value: string) => void data.set(key, String(value)),
  } as Storage;
  for (const target of [window, globalThis]) {
    Object.defineProperty(target, "localStorage", { value: storage, configurable: true, writable: true });
  }
}

const nativeProcessKill = process.kill.bind(process);

beforeAll(() => {
  process.kill = ((pid: number, signal?: NodeJS.Signals | number) => {
    if (signal === 0) {
      return nativeProcessKill(pid, signal);
    }
    throw new Error(
      `Tests must inject a process-kill mock instead of sending ${String(signal)} to pid ${pid}`,
    );
  }) as typeof process.kill;
});
