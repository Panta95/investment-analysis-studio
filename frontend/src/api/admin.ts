import type { BackupFolderInfo, BackupInfo, BackupListResponse } from "../types/admin";
import type { AutomationBackup } from "../types/automation";
import type { ReminderListResponse } from "../types/reminders";
import { API_BASE_URL, request } from "./http";
import { querySuffix } from "./query";

export async function listBackups(directory?: string): Promise<BackupListResponse> {
  const params = new URLSearchParams();
  if (directory?.trim()) params.set("directory", directory.trim());
  return request(`/api/admin/backups${querySuffix(params)}`);
}

export async function createBackup(directory?: string): Promise<BackupInfo> {
  return request("/api/admin/backups", {
    method: "POST",
    body: JSON.stringify({ directory: directory?.trim() || null })
  });
}

/** Si può scrivere in quella cartella? Non la salva. */
export async function checkBackupFolder(directory: string | null): Promise<BackupFolderInfo> {
  return request("/api/admin/backups/folder/check", { method: "POST", body: JSON.stringify({ directory }) });
}

/** La cartella dei backup per tutti; null torna a quella predefinita. */
export async function chooseBackupFolder(directory: string | null): Promise<BackupFolderInfo> {
  return request("/api/admin/backups/folder", { method: "PUT", body: JSON.stringify({ directory }) });
}

/** Accende, spegne o sposta il backup automatico (ora nel fuso delle Automazioni). */
export async function saveAutomaticBackup(enabled: boolean, time: string): Promise<AutomationBackup> {
  return request("/api/admin/backups/automatic", { method: "PUT", body: JSON.stringify({ enabled, time }) });
}

/** URL diretto per il download: il cookie di sessione viaggia da solo (same-origin). */
export function backupDownloadUrl(filename: string, directory?: string): string {
  const params = new URLSearchParams();
  if (directory?.trim()) params.set("directory", directory.trim());
  return `${API_BASE_URL}/api/admin/backups/${encodeURIComponent(filename)}${querySuffix(params)}`;
}

export function fullExportUrl(): string {
  return `${API_BASE_URL}/api/export/json`;
}

export async function getReminders(): Promise<ReminderListResponse> {
  return request("/api/reminders");
}
