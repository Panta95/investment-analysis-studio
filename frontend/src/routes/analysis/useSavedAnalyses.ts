import { useState } from "react";

import { deleteWatchlist, listWatchlists, saveWatchlist } from "../../api/analysis";
import { useConfirm } from "../../components/ConfirmDialog";
import type { AnalysisPreset } from "../../lib/analysisPreset";
import { presetFromServer, presetPayload } from "../../lib/analysisPreset";
import { errorMessage } from "../../lib/format";

interface SavedAnalysis {
  preset: AnalysisPreset;
  updatedAt: string;
}

interface SavedAnalysesOptions {
  /** Il nome dell'analisi aperta: sta nella configurazione, con la selezione. */
  savedName: string | null;
  setSavedName: (name: string | null) => void;
  /** La selezione a schermo come analisi salvabile. */
  currentPreset: (name: string) => AnalysisPreset;
  empty: boolean;
  applyPreset: (preset: AnalysisPreset) => void;
  clearSelection: () => void;
  setError: (message: string) => void;
  setNotice: (message: string) => void;
}

/** Le analisi salvate del Confronto: elenco, salvataggio, apertura ed eliminazione.
 *  Prima di sostituire una selezione non salvata si chiede conferma. */
export function useSavedAnalyses({
  savedName, setSavedName, currentPreset, empty, applyPreset, clearSelection, setError, setNotice,
}: SavedAnalysesOptions) {
  const confirm = useConfirm();
  const [saved, setSaved] = useState<SavedAnalysis[]>([]);
  const openSaved = saved.find((item) => item.preset.name === savedName);
  const savedDirty = Boolean(openSaved)
    && JSON.stringify(presetPayload(currentPreset(""))) !== JSON.stringify(presetPayload(openSaved!.preset));

  async function loadSaved() {
    try {
      const payload = await listWatchlists();
      setSaved(payload.results.flatMap((item) => {
        const preset = presetFromServer(item);
        return preset ? [{ preset, updatedAt: item.updated_at }] : [];
      }));
    } catch (current) {
      setError(errorMessage(current));
    }
  }

  async function saveAs(name: string) {
    const trimmed = name.trim();
    if (!trimmed || empty) return false;
    setError("");
    try {
      await saveWatchlist({ name: trimmed, payload: presetPayload(currentPreset(trimmed)) });
      setSavedName(trimmed);
      await loadSaved();
      setNotice(`Analisi «${trimmed}» salvata.`);
      return true;
    } catch (current) {
      setError(errorMessage(current));
      return false;
    }
  }

  async function mayReplace(): Promise<boolean> {
    if (empty || (openSaved && !savedDirty)) return true;
    return confirm({
      title: "Lasciare questa selezione?",
      message: openSaved ? `Le modifiche a «${openSaved.preset.name}» non sono salvate.` : "Questa selezione non è salvata.",
      confirmLabel: "Continua",
    });
  }

  async function openAnalysis(name: string) {
    const item = saved.find((entry) => entry.preset.name === name);
    if (!item || !await mayReplace()) return;
    applyPreset(item.preset);
    setSavedName(item.preset.name);
  }

  async function newAnalysis() {
    if (!await mayReplace()) return;
    clearSelection();
    setSavedName(null);
  }

  async function deleteSaved() {
    if (!openSaved) return;
    const confirmed = await confirm({
      title: "Elimina l'analisi salvata",
      message: `Vuoi eliminare «${openSaved.preset.name}»? La selezione resta a schermo, non salvata.`,
      confirmLabel: "Elimina",
      danger: true,
    });
    if (!confirmed) return;
    setError("");
    try {
      await deleteWatchlist(openSaved.preset.id);
      setSaved((current) => current.filter((item) => item.preset.id !== openSaved.preset.id));
      setSavedName(null);
    } catch (current) {
      setError(errorMessage(current));
    }
  }

  return { saved, savedName, openSaved, savedDirty, loadSaved, saveAs, openAnalysis, newAnalysis, deleteSaved };
}
