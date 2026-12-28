import { describe, expect, it } from "vitest";

import { readNdjson } from "../lib/ndjson";
import { inFlightLabel } from "../lib/refreshProgress";

/** Un corpo NDJSON spezzato in pezzi arbitrari, come lo consegna la rete. */
function bodyOf(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    }
  });
}

async function collect(chunks: string[]): Promise<Record<string, unknown>[]> {
  const events: Record<string, unknown>[] = [];
  for await (const event of readNdjson<Record<string, unknown>>(bodyOf(chunks))) {
    events.push(event);
  }
  return events;
}

describe("readNdjson", () => {
  it("legge una riga per evento", async () => {
    const events = await collect([
      '{"event":"start","total":2}\n',
      '{"event":"done","results":[],"summary":{"total":0}}\n'
    ]);

    expect(events.map((event) => event.event)).toEqual(["start", "done"]);
  });

  it("ricompone una riga spezzata fra due chunk", async () => {
    // È il caso che rompe l'implementazione ingenua: un chunk non coincide con
    // una riga, e può portarne mezza.
    const events = await collect(['{"event":"start","to', 'tal":7}\n']);

    expect(events).toEqual([{ event: "start", total: 7 }]);
  });

  it("legge più righe arrivate nello stesso chunk", async () => {
    const events = await collect([
      '{"event":"start","total":2}\n{"event":"item","index":1}\n{"event":"item","index":2}\n'
    ]);

    expect(events).toHaveLength(3);
    expect(events[2]).toMatchObject({ index: 2 });
  });

  it("legge l'ultima riga anche senza newline finale", async () => {
    const events = await collect(['{"event":"start","total":1}']);

    expect(events).toEqual([{ event: "start", total: 1 }]);
  });

  it("ignora le righe vuote", async () => {
    const events = await collect(['{"event":"start","total":0}\n\n\n']);

    expect(events).toHaveLength(1);
  });

  it("non perde gli accenti spezzati a metà carattere", async () => {
    // "già" in UTF-8 è multi-byte: se il decoder non lavora in streaming, un
    // chunk che taglia il carattere a metà produce un rombo nero.
    const encoded = new TextEncoder().encode('{"event":"item","message":"già"}\n');
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoded.slice(0, 30));
        controller.enqueue(encoded.slice(30));
        controller.close();
      }
    });

    const events: Record<string, unknown>[] = [];
    for await (const event of readNdjson<Record<string, unknown>>(stream)) {
      events.push(event);
    }

    expect(events[0]).toMatchObject({ message: "già" });
  });
});

describe("inFlightLabel", () => {
  const idle = {
    running: true,
    total: 3,
    labels: ["VWCE", "URTH", "Cambi"],
    results: [] as unknown[],
    current: null,
    summary: null,
    error: ""
  };

  it("nomina la riga in lavorazione, non l'ultima finita", () => {
    // Il difetto che questo chiude: il banner contava la riga in corso e la
    // nominava con quella già conclusa, così su tre voci diceva "2 di 3 — VWCE"
    // mentre VWCE era finito e stava scaricando URTH.
    const state = { ...idle, results: [{ label: "VWCE" }] };

    expect(inFlightLabel(state)).toBe("URTH");
  });

  it("nomina la prima ancora prima che arrivi qualcosa", () => {
    expect(inFlightLabel(idle)).toBe("VWCE");
  });

  it("non inventa un nome quando sono finite tutte", () => {
    const state = { ...idle, results: [{}, {}, {}] };

    expect(inFlightLabel(state)).toBe("");
  });

  it("resta muto se i nomi non sono arrivati", () => {
    expect(inFlightLabel({ ...idle, labels: [] })).toBe("");
  });
});
