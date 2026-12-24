// Browser persistence is optional: blocked site data throws SecurityError on
// access and a full/disabled store throws on write, so callers degrade to
// in-memory state instead of aborting app startup or live updates.
export function defaultStorage() {
  try {
    return globalThis.localStorage ?? null;
  } catch {
    return null;
  }
}

export function readStorageItem(storage, key) {
  try {
    return storage?.getItem?.(key) ?? null;
  } catch {
    return null;
  }
}

export function writeStorageItem(storage, key, value) {
  try {
    storage?.setItem?.(key, value);
  } catch {
    // Persistence is optional when browser storage is unavailable/full.
  }
}
