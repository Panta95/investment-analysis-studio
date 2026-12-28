type DraftStorage = Pick<Storage, "getItem" | "setItem" | "removeItem" | "key" | "length">;

export function draftStorage(): DraftStorage | null {
  try { return window.sessionStorage; } catch { return null; }
}

export function clearDraftPrefix(prefix: string, storage = draftStorage()) {
  if (!storage) return;
  try {
    for (let index = storage.length - 1; index >= 0; index--) {
      const key = storage.key(index);
      if (key?.startsWith(prefix)) storage.removeItem(key);
    }
  } catch { /* Lo storage può essere disabilitato dal browser. */ }
}
