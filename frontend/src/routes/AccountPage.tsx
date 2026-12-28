import { FormEvent, useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { fullExportUrl } from "../api/admin";
import { changePassword, closeSession, listSessions, logoutOtherSessions, updateMe } from "../api/auth";
import { useAuth } from "../auth/AuthContext";
import ApiTokensCard from "../components/ApiTokensCard";
import { canUseAssistant } from "../lib/assistantAccess";
import { NewPasswordField } from "../components/AuthCard";
import { initials, profileLabel } from "../components/ProfileMenu";
import Icon from "../components/ui/Icon";
import { Card, PageHead } from "../components/ui/Layout";
import { Pill } from "../components/ui/Pill";
import SidePanel, { PanelFormActions } from "../components/ui/SidePanel";
import { GuideHelp } from "../guide/GuideHelp";
import { errorMessage, formatDateTime } from "../lib/format";
import type { SessionInfo, SessionListResponse } from "../types/auth";

/** Entro cinque minuti l'ultimo uso è "adesso": il backend lo riscrive con
 *  quella grana, non a ogni richiesta. */
const NOW_WINDOW_MS = 5 * 60 * 1000;

function lastUse(session: SessionInfo): string {
  const time = new Date(session.last_used_at).getTime();
  if (session.current || (Number.isFinite(time) && Date.now() - time < NOW_WINDOW_MS)) return "adesso";
  return formatDateTime(session.last_used_at);
}

function ttlLabel(hours: number | null | undefined): string | null {
  if (!hours) return null;
  const days = hours / 24;
  return Number.isInteger(days) ? `${days} ${days === 1 ? "giorno" : "giorni"}` : `${Math.round(hours)} ore`;
}

const IN_FILE = ["Conti e movimenti", "Portafogli e loro posizioni", "Operazioni dei portafogli reali"];
const NOT_IN_FILE = ["Schede degli strumenti e prezzi", "Composizioni dei fondi", "Obiettivi, gruppi e analisi salvate", "Zainetto, scenari fiscali e cronologia"];

export default function AccountPage() {
  const { user, isAdmin, managedProfiles, refresh } = useAuth();
  const [sessions, setSessions] = useState<SessionListResponse | null>(null);
  const [panel, setPanel] = useState<"password" | "name" | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  const loadSessions = useCallback(async () => {
    try {
      setSessions(await listSessions());
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }, []);

  useEffect(() => {
    void loadSessions();
  }, [loadSessions]);

  async function run(action: () => Promise<void>, done: string) {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await action();
      setMessage(done);
      await loadSessions();
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setBusy(false);
    }
  }

  if (!user) return null;
  const rows = sessions?.results ?? [];
  const others = rows.filter((session) => !session.current).length;
  const ttl = ttlLabel(sessions?.ttl_hours);
  const managed = managedProfiles.length;

  return <main className="workspace-page">
    <section className="page-section profile-page">
    <PageHead
      leading={<span className="avatar avatar-large" aria-hidden="true">{initials(user)}</span>}
      eyebrow="Il tuo profilo"
      title={profileLabel(user)}
      badges={<Pill tone="measured" plain>{isAdmin ? "Amministratore" : "Utente secondario"}</Pill>}
      help={<GuideHelp topic="profilo-permessi" />}
      meta={<>
        <span>username <b className="figure">{user.username}</b></span>
        <span>dal {formatDateTime(user.created_at).slice(0, 10)}</span>
        {isAdmin
          ? managed ? <span>gestisci {managed} {managed === 1 ? "persona" : "persone"}</span> : null
          : <span>{user.can_delete ? "può cancellare" : "non può cancellare"}</span>}
      </>}
      actions={<>
        <button className="button" type="button" onClick={() => setPanel("password")}><Icon name="lock" />Cambia password</button>
        <button className="button" type="button" onClick={() => setPanel("name")}><Icon name="edit" />Nome visualizzato</button>
      </>}
    />

    {error ? <div className="error-banner">{error}</div> : null}
    {message ? <div className="status-banner" role="status">{message}</div> : null}

    <Card title="Dove sei collegato"
      aside={sessions ? `${rows.length} ${rows.length === 1 ? "sessione attiva" : "sessioni attive"}${ttl ? ` · durano ${ttl} dall'ultimo uso` : ""}` : null}>
      <div className="table-scroll">
        <table className="data-table sessions-table">
          <thead>
            <tr><th>Dispositivo</th><th>Aperta il</th><th>Ultimo uso</th><th>Scade</th><th><span className="sr-only">Azioni</span></th></tr>
          </thead>
          <tbody>
            {rows.map((session) => <tr key={session.id}>
              <td>
                <b>{session.device || "Dispositivo non registrato"}</b>
                {session.current ? <> <Pill tone="measured">questa sessione</Pill></> : null}
                <span className="sub figure">{session.id}</span>
              </td>
              <td className="figure">{formatDateTime(session.created_at)}</td>
              <td className="figure">{lastUse(session)}</td>
              <td className="figure">{formatDateTime(session.expires_at)}</td>
              <td className="num">
                {session.current ? null : <button className="button button-small" type="button" disabled={busy}
                  aria-label={`Chiudi la sessione ${session.device || session.id}`}
                  onClick={() => void run(() => closeSession(session.id), "Sessione chiusa: su quel dispositivo serve di nuovo l'accesso.")}>Chiudi</button>}
              </td>
            </tr>)}
          </tbody>
        </table>
      </div>
      <div className="more-row">
        <span>Cambiare la password chiude tutte le altre sessioni.</span>
        {others > 0 ? <button className="button button-small" type="button" disabled={busy}
          onClick={() => void run(logoutOtherSessions, "Le sessioni sugli altri dispositivi sono state chiuse.")}>Esci da tutte le altre</button> : null}
      </div>
    </Card>

    <Card title="I tuoi dati" aside="esportazione contabile personale">
      <div className="export-scope">
        <div>
          <span className="label">Nel file</span>
          <ul className="export-yes">{IN_FILE.map((item) => <li key={item}><Icon name="ok" />{item}</li>)}</ul>
        </div>
        <div>
          <span className="label">Non nel file</span>
          <ul className="export-no">{NOT_IN_FILE.map((item) => <li key={item}><Icon name="x" />{item}</li>)}</ul>
        </div>
      </div>
      <div className="more-row export-row">
        <span>Un file JSON da conservare o leggere altrove: <b>non si reimporta</b>. Per una copia completa da ripristinare c&apos;è il{" "}
          {isAdmin ? <Link to="/users?tab=backup">backup del database</Link> : "backup del database, che fa l'utente principale"}.</span>
        <a className="button" href={fullExportUrl()}><Icon name="download" />Esporta i miei dati</a>
      </div>
    </Card>

    {canUseAssistant(user) ? <ApiTokensCard /> : null}

    {panel === "password" ? <PasswordPanel onClose={() => setPanel(null)} onDone={async () => {
      setPanel(null);
      setMessage("Password aggiornata. Le sessioni sugli altri dispositivi sono state chiuse.");
      await loadSessions();
    }} /> : null}
    {panel === "name" ? <NamePanel current={user.display_name ?? ""} onClose={() => setPanel(null)} onDone={async () => {
      setPanel(null);
      setMessage("Nome visualizzato aggiornato.");
      await refresh();
    }} /> : null}
    </section>
  </main>;
}

function PasswordPanel({ onClose, onDone }: { onClose: () => void; onDone: () => Promise<void> }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (next !== confirm) { setError("Le due password non coincidono."); return; }
    setSaving(true);
    setError("");
    try {
      await changePassword({ current_password: current, new_password: next });
      await onDone();
    } catch (currentError) {
      setError(errorMessage(currentError));
      setSaving(false);
    }
  }

  return <SidePanel title="Cambia password" onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit}>
      <label className="field-stack compact-field">
        <span>Password attuale</span>
        <input type="password" value={current} autoComplete="current-password" onChange={(event) => setCurrent(event.target.value)} />
      </label>
      <NewPasswordField label="Nuova password" value={next} onChange={setNext} className="field-stack compact-field" />
      <label className="field-stack compact-field">
        <span>Conferma nuova password</span>
        <input type="password" value={confirm} autoComplete="new-password" onChange={(event) => setConfirm(event.target.value)} />
      </label>
      <p className="panel-note">Le sessioni sugli altri dispositivi si chiudono; questa resta aperta.</p>
      {error ? <div className="error-banner">{error}</div> : null}
      <PanelFormActions submit="Aggiorna password" disabled={saving} onCancel={onClose} />
    </form>
  </SidePanel>;
}

function NamePanel({ current, onClose, onDone }: { current: string; onClose: () => void; onDone: () => Promise<void> }) {
  const [name, setName] = useState(current);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      await updateMe({ display_name: name.trim() || null });
      await onDone();
    } catch (currentError) {
      setError(errorMessage(currentError));
      setSaving(false);
    }
  }

  return <SidePanel title="Nome visualizzato" onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit}>
      <label className="field-stack compact-field">
        <span>Nome</span>
        <input value={name} maxLength={120} placeholder="Facoltativo: senza, compare lo username" onChange={(event) => setName(event.target.value)} />
      </label>
      <p className="panel-note">Compare nel menu del profilo e, per l&apos;utente principale, nell&apos;elenco degli utenti.</p>
      {error ? <div className="error-banner">{error}</div> : null}
      <PanelFormActions submit="Salva" disabled={saving} onCancel={onClose} />
    </form>
  </SidePanel>;
}
