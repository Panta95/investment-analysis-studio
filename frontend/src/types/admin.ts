import type { AutomationBackup } from "./automation";

export interface BackupInfo {
  filename: string;
  size_bytes: number;
  created_at: string;
  directory: string;
  /** Versione dell'app e dello schema che l'hanno scritto; null per i backup
   *  fatti prima che si annotassero. */
  app_version?: string | null;
  schema_version?: number | null;
}

export interface BackupFolderInfo {
  directory: string;
  /** La cartella predefinita (data/backups) o una scelta. */
  default: boolean;
  writable: boolean;
  problem?: string | null;
  free_bytes?: number | null;
  total_bytes?: number | null;
}

export interface BackupListResponse {
  directory: string;
  results: BackupInfo[];
  folder?: BackupFolderInfo | null;
  /** Quanti backup si tengono per cartella. */
  keep_last?: number;
  /** Quanto occupa oggi il database. */
  database_bytes?: number | null;
  automatic?: AutomationBackup | null;
}
