import { describe, expect, it } from "vitest";
import { downloadLine } from "../lib/downloadActivity";
import type { DownloadActivity, RunningDownload } from "../types/downloadActivity";

const item = (activity: string, label: string): RunningDownload => ({
  activity, label, card_id: null, source: "manual", started_at: "2026-11-07T10:00:00+00:00",
});
const idle: DownloadActivity = { busy: false, running: [], total: 0, done: 0, pending: 0 };

describe("fascia dei download", () => {
  it("non c'è quando non si scarica niente", () => {
    expect(downloadLine(null)).toBeNull();
    expect(downloadLine(idle)).toBeNull();
  });

  it("dice cosa scarica, di chi e a che punto è il lotto", () => {
    const line = downloadLine({
      ...idle, busy: true, total: 5, done: 1,
      running: [item("history", "VWCE"), item("quotes", "VWCE"), item("history", "SWDA")],
    });
    expect(line).toEqual({ title: "Scarico prezzi storici e quotazioni", names: "VWCE, SWDA", progress: "2 di 5", share: 0.2 });
  });

  it("oltre tre nomi riassume, e per le automazioni conta la coda", () => {
    const line = downloadLine({
      ...idle, busy: true, pending: 3,
      running: ["A", "B", "C", "D", "E"].map((name) => item("holdings", name)),
    });
    expect(line?.title).toBe("Scarico composizioni");
    expect(line?.names).toBe("A, B, C e altri 2");
    expect(line?.progress).toBe("altri 3 in coda");
    expect(line?.share).toBeNull();
  });

  it("fra una voce e l'altra di un lotto resta, senza nomi", () => {
    const line = downloadLine({ ...idle, busy: true, total: 4, done: 4 });
    expect(line).toEqual({ title: "Aggiornamento in corso", names: "", progress: "4 di 4", share: 1 });
  });
});
