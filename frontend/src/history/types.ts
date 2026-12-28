export interface HistoryResources { portfolio_ids: string[]; account_ids: string[]; card_ids: string[] }
export interface HistoryAction {
  id: string; kind: string; operation: "insert" | "update" | "delete"; label: string;
  created_at: string; state: "applied" | "undone"; resources: HistoryResources;
}
export interface HistoryState {
  revision: number; can_undo: boolean; can_redo: boolean;
  undo_action: HistoryAction | null; redo_action: HistoryAction | null;
  undo_unavailable: { code: string; message: string } | null;
  redo_unavailable: { code: string; message: string } | null;
  limits: { max_actions: number; retention_days: number }; actions: HistoryAction[];
}
export interface HistoryResponse { state: HistoryState; resources: HistoryResources }
export interface HistoryChange { resources: HistoryResources; all: boolean; external: boolean; revision: number }
