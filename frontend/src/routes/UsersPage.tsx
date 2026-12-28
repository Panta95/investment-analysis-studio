import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { createBackup, listBackups } from "../api/admin";
import { listUsers } from "../api/auth";
import { useAuth } from "../auth/AuthContext";
import Icon from "../components/ui/Icon";
import { PageHead } from "../components/ui/Layout";
import ViewTabs, { TabCount } from "../components/ui/ViewTabs";
import { GuideHelp } from "../guide/GuideHelp";
import { errorMessage } from "../lib/format";
import type { BackupListResponse } from "../types/admin";
import type { UserAdminRow } from "../types/auth";
import { BackupTab } from "./users/BackupPanel";
import { USERS_TABS, formatWhen, parseUsersTab, plural, type UsersTab } from "./users/model";
import { PeopleCards } from "./users/PeopleCards";
import { AssistantAccessAdmin } from "./users/AssistantAccessAdmin";
import { NewUserPanel, UsersTable } from "./users/UsersTable";

/**
 * Utenti e profili, a tre linguette: gli utenti che accedono, le persone
 * gestite e i backup. Il pulsante primario della testata cambia con la scheda.
 */
export default function UsersPage() {
  const { user, managedProfiles } = useAuth();
  const [params, setParams] = useSearchParams();
  const tab = parseUsersTab(params.get("tab"));
  const [users, setUsers] = useState<UserAdminRow[] | null>(null);
  const [backups, setBackups] = useState<BackupListResponse | null>(null);
  const [panel, setPanel] = useState<"new-user" | "new-person" | null>(null);
  const [backupBusy, setBackupBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  const loadUsers = useCallback(async () => {
    try {
      setUsers((await listUsers()).results);
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }, []);

  const loadBackups = useCallback(async () => {
    try {
      setBackups(await listBackups());
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }, []);

  useEffect(() => {
    void loadUsers();
    void loadBackups();
  }, [loadUsers, loadBackups]);

  const notify = useMemo(() => ({
    done: (text: string) => { setError(""); setMessage(text); },
    failed: (failure: unknown) => { setMessage(""); setError(errorMessage(failure)); }
  }), []);

  function chooseTab(next: UsersTab) {
    setMessage("");
    setError("");
    setParams((current) => {
      const updated = new URLSearchParams(current);
      if (next === "utenti") updated.delete("tab");
      else updated.set("tab", next);
      return updated;
    }, { replace: true });
  }

  async function runBackup() {
    setBackupBusy(true);
    setError("");
    setMessage("");
    try {
      const backup = await createBackup();
      await loadBackups();
      setMessage(`Backup creato: ${backup.filename}.`);
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setBackupBusy(false);
    }
  }

  const disabled = (users ?? []).filter((item) => !item.is_active).length;
  const latest = backups?.results[0];
  const counts: Record<UsersTab, number | null> = {
    utenti: users?.length ?? null,
    persone: managedProfiles.length,
    backup: backups?.results.length ?? null
  };

  const action = tab === "utenti"
    ? <button className="button button-primary" type="button" onClick={() => setPanel("new-user")}><Icon name="plus" />Nuovo utente</button>
    : tab === "persone"
      ? <button className="button button-primary" type="button" onClick={() => setPanel("new-person")}><Icon name="plus" />Nuova persona</button>
      : <button className="button button-primary" type="button" disabled={backupBusy} onClick={() => void runBackup()}>
        <Icon name={backupBusy ? "clock" : "db"} />{backupBusy ? "Backup in corso…" : "Crea backup adesso"}</button>;

  return <main className="workspace-page">
    <section className="page-section users-page">
      <div className="page-band full-bleed">
        <PageHead eyebrow="Amministrazione" title="Utenti e profili"
          help={<GuideHelp topic={tab === "backup" ? "export-backup" : tab === "persone" ? "persone-gestite" : "profilo-permessi"} />}
          meta={<>
            {users ? <span>{plural(users.length, "utente", "utenti")}{disabled ? `, ${disabled} ${disabled === 1 ? "disabilitato" : "disabilitati"}` : ""}</span> : null}
            <span>{plural(managedProfiles.length, "persona gestita", "persone gestite")}</span>
            {backups ? <span>ultimo backup <b>{latest ? formatWhen(latest.created_at) : "mai"}</b></span> : null}
          </>}
          actions={action} />
        <ViewTabs label="Schede di Utenti e profili" tabs={USERS_TABS} active={tab} onChoose={chooseTab}
          after={(value) => <TabCount value={counts[value]} />} />
      </div>

      {error ? <div className="error-banner" role="alert">{error}</div> : null}
      {message ? <div className="status-banner" role="status">{message}</div> : null}

      {tab === "utenti" && users ? <UsersTable users={users} selfId={user?.id} onChanged={loadUsers} notify={notify} /> : null}
      {tab === "utenti" && users ? <AssistantAccessAdmin users={users} notify={notify} /> : null}
      {tab === "persone" ? <PeopleCards creating={panel === "new-person"} onCreate={() => setPanel("new-person")}
        onCloseCreate={() => setPanel(null)} notify={notify} /> : null}
      {tab === "backup" ? <BackupTab data={backups} onChanged={loadBackups} notify={notify} /> : null}

      {panel === "new-user" ? <NewUserPanel onClose={() => setPanel(null)} onDone={async (text) => {
        setPanel(null);
        await loadUsers();
        notify.done(text);
      }} /> : null}
    </section>
  </main>;
}
