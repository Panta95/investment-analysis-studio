import { clearDraftPrefix, draftStorage } from "./sessionDraft";
import { presetFromStored, presetPayload, type AnalysisPreset } from "./analysisPreset";

const PREFIX = "investimenti:analysis-draft:";
export function readAnalysisDraft(userId: string, storage = draftStorage()): AnalysisPreset | null {
  if (!storage) return null;
  try {
    const raw = storage.getItem(PREFIX + userId);
    return raw ? presetFromStored(JSON.parse(raw), true) : null;
  } catch { return null; }
}

export function writeAnalysisDraft(userId: string, draft: AnalysisPreset, storage = draftStorage()) {
  if (!storage) return;
  try {
    storage.setItem(PREFIX + userId, JSON.stringify({ ...presetPayload(draft), id: "draft", name: "Bozza", savedName: draft.savedName ?? null }));
  } catch { /* La consultazione resta disponibile anche senza storage. */ }
}

export function clearAnalysisDrafts(storage = draftStorage()) { clearDraftPrefix(PREFIX, storage); }
