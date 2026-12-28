/** Spezza un flusso NDJSON in oggetti, uno per riga.
 *
 * Sta in `lib` e non accanto al client per una ragione sola: qui non si tocca
 * né `window` né `fetch`, quindi è verificabile senza un DOM finto. È anche il
 * punto più delicato del formato — un chunk non coincide con una riga, può
 * portarne tre o mezza — e merita di stare in una funzione sua.
 */
export async function* readNdjson<T>(
  body: ReadableStream<Uint8Array>,
  signal?: AbortSignal
): AsyncGenerator<T> {
  const reader = body.getReader();
  // `stream: true` è quello che tiene insieme i caratteri multi-byte spezzati
  // fra due chunk: senza, un accento tagliato a metà diventa un rombo nero.
  const decoder = new TextDecoder();
  let buffer = "";
  let complete = false;
  const cancel = () => { void reader.cancel().catch(() => {}); };
  signal?.addEventListener("abort", cancel, { once: true });

  try {
    for (;;) {
      signal?.throwIfAborted();
      const { done, value } = await reader.read();
      signal?.throwIfAborted();
      if (done) { complete = true; break; }
      buffer += decoder.decode(value, { stream: true });

      let newline = buffer.indexOf("\n");
      while (newline >= 0) {
        const line = buffer.slice(0, newline).trim();
        buffer = buffer.slice(newline + 1);
        signal?.throwIfAborted();
        if (line) yield JSON.parse(line) as T;
        newline = buffer.indexOf("\n");
      }
    }
    // L'ultima riga può arrivare senza newline finale.
    const tail = buffer.trim();
    if (tail) yield JSON.parse(tail) as T;
  } finally {
    signal?.removeEventListener("abort", cancel);
    if (!complete) await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
