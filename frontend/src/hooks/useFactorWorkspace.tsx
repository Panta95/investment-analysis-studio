import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from "react";
import { useAuth } from "../auth/AuthContext";
import { readFactorDraft, readFactorSavedId, writeFactorDraft } from "../lib/factorDraft";
import type { FactorAnalysisRequest, FactorAnalysisResult } from "../types/factorAnalysis";

/** L'ultimo calcolo e la configurazione con cui è stato chiesto. */
export interface FactorRun { result: FactorAnalysisResult; request: FactorAnalysisRequest }
type Workspace = { request: FactorAnalysisRequest; savedId: string | null; run: FactorRun | null };
const FactorWorkspace = createContext<{
  read: () => Workspace | null;
  save: (request: FactorAnalysisRequest, savedId: string | null) => void;
  keep: (run: FactorRun | null) => void;
} | null>(null);

/** Il provider è rimontato al cambio utente. La bozza (e la configurazione
 * salvata da cui parte) sopravvive al reload nella stessa scheda; l'ultimo
 * risultato resta solo in memoria, finché si naviga nell'app. */
export function FactorWorkspaceProvider({ children }: { children: ReactNode }) {
  const { dataUserId } = useAuth();
  const userId = dataUserId!;
  const [initial] = useState(() => readFactorDraft(userId));
  const workspace = useRef<Workspace | null>(initial ? { request: initial, savedId: readFactorSavedId(userId), run: null } : null);
  const save = useCallback((request: FactorAnalysisRequest, savedId: string | null) => {
    workspace.current = { request, savedId, run: workspace.current?.run ?? null };
    writeFactorDraft(userId, request, undefined, savedId);
  }, [userId]);
  const keep = useCallback((run: FactorRun | null) => {
    if (workspace.current) workspace.current = { ...workspace.current, run };
  }, []);
  const value = useMemo(() => ({ read: () => workspace.current, save, keep }), [save, keep]);
  return <FactorWorkspace.Provider value={value}>{children}</FactorWorkspace.Provider>;
}
export function useFactorWorkspace() {
  const workspace = useContext(FactorWorkspace);
  if (!workspace) throw new Error("FactorWorkspaceProvider mancante");
  return workspace;
}
