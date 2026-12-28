import { FormEvent, useState } from "react";

import { createUser, deleteUser, revokeUserSessions, updateUser } from "../../api/auth";
import { NewPasswordField } from "../../components/AuthCard";
import { useAuth } from "../../auth/AuthContext";
import { useConfirm } from "../../components/ConfirmDialog";
import { initials, profileLabel } from "../../components/ProfileMenu";
import { Card } from "../../components/ui/Layout";
import { MoreMenu, type MenuItem } from "../../components/ui/Menu";
import { Pill } from "../../components/ui/Pill";
import SidePanel, { PanelFormActions } from "../../components/ui/SidePanel";
import Switch from "../../components/ui/Switch";
import { errorMessage, formatDateTime } from "../../lib/format";
import type { UserAdminRow } from "../../types/auth";
import { formatWhen } from "./model";

type Notify = { done: (message: string) => void; failed: (error: unknown) => void };

/**
 * Gli utenti che accedono: "Può cancellare" e "Cripto" sono interruttori nella
 * riga che salvano subito, il resto (password, sessioni, disabilita, elimina) sta nel menu ⋯.
 */
export function UsersTable({ users, selfId, onChanged, notify }: {
  users: UserAdminRow[];
  selfId: string | undefined;
  onChanged: () => Promise<void>;
  notify: Notify;
}) {
  const confirm = useConfirm();
  const { refresh: refreshSession } = useAuth();
  const [busy, setBusy] = useState<string | null>(null);
  const [resetting, setResetting] = useState<UserAdminRow | null>(null);

  async function run(user: UserAdminRow, action: () => Promise<unknown>, done: string) {
    setBusy(user.id);
    try {
      await action();
      await onChanged();
      notify.done(done);
    } catch (error) {
      notify.failed(error);
    } finally {
      setBusy(null);
    }
  }

  async function toggleAssistant(user: UserAdminRow, checked: boolean) {
    const name = profileLabel(user);
    if (!checked) {
      const ok = await confirm({
        title: "Spegni l'accesso per l'assistente",
        message: `Spegnere l'accesso dell'assistente per ${name}? I suoi token vengono revocati e l'accesso torna in pausa. Se lo riaccendi, dovrà creare token nuovi.`,
        confirmLabel: "Spegni e revoca i token",
        danger: true
      });
      if (!ok) return;
    }
    await run(user, () => updateUser(user.id, { api_tokens_enabled: checked }),
      checked ? `${name} può creare token per l'assistente dal suo profilo.` : `Accesso per l'assistente spento per ${name}: token revocati.`);
  }

  function items(user: UserAdminRow): MenuItem[] {
    const name = profileLabel(user);
    const admin = user.role === "admin";
    const self = user.id === selfId;
    // La propria password si cambia dal profilo: reimpostarla da qui chiuderebbe
    // anche questa sessione.
    const list: MenuItem[] = [self
      ? { label: "Cambia password", hint: "Da Il tuo profilo", to: "/account" }
      : { label: "Reimposta password", hint: "Chiude le sue sessioni", onSelect: () => setResetting(user) }];
    if (!self) {
      list.push({
        label: "Chiudi le sue sessioni", hint: "Per un dispositivo perso; rientra col login",
        onSelect: () => void run(user, () => revokeUserSessions(user.id), `Sessioni di ${name} chiuse: dovrà rifare l'accesso.`)
      });
    }
    if (!admin) {
      list.push({
        label: user.is_active ? "Disabilita" : "Riattiva",
        hint: user.is_active ? "Non può più entrare; i dati restano" : "Può entrare di nuovo",
        onSelect: () => void run(user, () => updateUser(user.id, { is_active: !user.is_active }),
          user.is_active ? `Utente disabilitato: ${name}. Le sue sessioni sono chiuse.` : `Utente riattivato: ${name}.`)
      });
      list.push({
        label: "Elimina utente", hint: "Con i suoi conti, portafogli e analisi", danger: true, separated: true,
        onSelect: async () => {
          const ok = await confirm({
            title: "Elimina utente",
            message: `Eliminare definitivamente ${name}? Si eliminano anche i suoi conti, portafogli, operazioni e analisi. Fai prima un backup.`,
            confirmLabel: "Elimina",
            danger: true
          });
          if (ok) await run(user, () => deleteUser(user.id), `Utente eliminato: ${name}.`);
        }
      });
    }
    return list;
  }

  return <Card className="users-card">
    <div className="table-scroll">
      <table className="data-table users-table">
        <thead>
          <tr>
            <th>Utente</th><th>Ruolo</th><th>Può cancellare</th><th>Cripto</th><th>Assistente</th><th>Stato</th><th>Ultimo uso</th>
            <th className="num">Sessioni</th><th>Creato</th><th><span className="sr-only">Azioni</span></th>
          </tr>
        </thead>
        <tbody>
          {users.map((user) => {
            const admin = user.role === "admin";
            const name = profileLabel(user);
            return <tr key={user.id} className={user.is_active ? undefined : "is-muted"} data-username={user.username}>
              <td>
                <div className="who-cell">
                  <span className={`avatar avatar-medium${user.is_active ? "" : " avatar-soft"}`} aria-hidden="true">{initials(user)}</span>
                  <span>
                    <b>{name}</b>{user.id === selfId ? <> <Pill tone="neutral" plain>tu</Pill></> : null}
                    <span className="sub figure">{user.username}</span>
                  </span>
                </div>
              </td>
              <td>{admin ? <Pill tone="measured" plain>Principale</Pill> : "Secondario"}</td>
              <td>{admin ? <span className="muted">sempre</span> : <Switch checked={user.can_delete} disabled={busy === user.id}
                onChange={(checked) => void run(user, () => updateUser(user.id, { can_delete: checked }),
                  checked ? `${name} può cancellare i propri dati.` : `${name} non può più cancellare.`)}>
                <span className="sr-only">{name} può cancellare</span>
              </Switch>}</td>
              <td><Switch checked={Boolean(user.crypto_enabled)} disabled={busy === user.id}
                // Le proprie cripto cambiano la navigazione: la sessione si rilegge.
                onChange={(checked) => void run(user, async () => { await updateUser(user.id, { crypto_enabled: checked }); if (user.id === selfId) await refreshSession(); },
                  checked ? `${name} vede la sezione Cripto.` : `${name} non vede più la sezione Cripto; i suoi dati restano.`)}>
                <span className="sr-only">Sezione Cripto per {name}</span>
              </Switch></td>
              <td>{admin ? <span className="muted">sempre</span> : <Switch checked={Boolean(user.api_tokens_enabled)} disabled={busy === user.id}
                onChange={(checked) => void toggleAssistant(user, checked)}>
                <span className="sr-only">Accesso per l&apos;assistente di {name}</span>
              </Switch>}</td>
              <td>{user.is_active ? <Pill tone="measured">Attivo</Pill> : <Pill tone="neutral">Disabilitato</Pill>}</td>
              <td className="figure">{user.last_used_at ? formatWhen(user.last_used_at) : <span className="muted">mai</span>}</td>
              <td className="num">{user.session_count ?? 0}</td>
              <td className="figure">{formatDateTime(user.created_at).slice(0, 10)}</td>
              <td className="num"><MoreMenu label={`Azioni su ${user.username}`} items={items(user)} /></td>
            </tr>;
          })}
        </tbody>
      </table>
    </div>
    <p className="card-note">Gli utenti secondari vedono e modificano solo i propri dati. &quot;Può cancellare&quot; consente di eliminare portafogli, conti e operazioni; &quot;Cripto&quot; mostra la sezione delle cripto-attività, che gli altri non vedono; &quot;Assistente&quot; permette di creare token per l&apos;assistente sui propri dati, dal proprio profilo, e spegnerlo revoca i suoi token. Gli interruttori salvano subito.</p>
    {resetting ? <ResetPasswordPanel user={resetting} onClose={() => setResetting(null)} onDone={async (message) => {
      setResetting(null);
      await onChanged();
      notify.done(message);
    }} /> : null}
  </Card>;
}

function ResetPasswordPanel({ user, onClose, onDone }: { user: UserAdminRow; onClose: () => void; onDone: (message: string) => Promise<void> }) {
  const [password, setPassword] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const name = profileLabel(user);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (password.length < 8) { setError("La nuova password deve avere almeno 8 caratteri."); return; }
    setSaving(true);
    setError("");
    try {
      await updateUser(user.id, { password });
      await onDone(`Password di ${name} reimpostata: le sue sessioni sono chiuse.`);
    } catch (currentError) {
      setError(errorMessage(currentError));
      setSaving(false);
    }
  }

  return <SidePanel title={`Reimposta la password di ${name}`} onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit}>
      <NewPasswordField label="Nuova password" value={password} onChange={setPassword} className="field-stack compact-field" />
      <p className="panel-note">Le sessioni aperte di {name} si chiudono: rientra con la password nuova, che poi può cambiare da Il tuo profilo.</p>
      {error ? <div className="error-banner">{error}</div> : null}
      <PanelFormActions submit="Reimposta password" disabled={saving} onCancel={onClose} />
    </form>
  </SidePanel>;
}

export function NewUserPanel({ onClose, onDone }: { onClose: () => void; onDone: (message: string) => Promise<void> }) {
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [canDelete, setCanDelete] = useState(false);
  const [crypto, setCrypto] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!username.trim() || !password) { setError("Inserisci username e password."); return; }
    setSaving(true);
    setError("");
    try {
      await createUser({ username: username.trim(), password, display_name: displayName.trim() || null, can_delete: canDelete, crypto_enabled: crypto });
      await onDone(`Utente ${displayName.trim() || username.trim()} creato: al primo accesso cambi la password da Il tuo profilo.`);
    } catch (currentError) {
      setError(errorMessage(currentError));
      setSaving(false);
    }
  }

  return <SidePanel title="Nuovo utente" onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit}>
      <label className="field-stack compact-field">
        <span>Username</span>
        <input value={username} autoComplete="off" maxLength={32} onChange={(event) => setUsername(event.target.value)} />
        <small className="field-hint">3–32 caratteri fra lettere, numeri, punto, trattino e underscore</small>
      </label>
      <label className="field-stack compact-field">
        <span>Nome visualizzato</span>
        <input value={displayName} maxLength={120} placeholder="Facoltativo" onChange={(event) => setDisplayName(event.target.value)} />
      </label>
      <NewPasswordField label="Password iniziale" value={password} onChange={setPassword} className="field-stack compact-field" />
      <label className="check-line">
        <input type="checkbox" checked={canDelete} onChange={(event) => setCanDelete(event.target.checked)} />
        <span>Può cancellare portafogli, conti e operazioni propri</span>
      </label>
      <label className="check-line">
        <input type="checkbox" checked={crypto} onChange={(event) => setCrypto(event.target.checked)} />
        <span>Vede la sezione Cripto</span>
      </label>
      <p className="panel-note">È un utente secondario: vede e modifica solo i propri dati.</p>
      {error ? <div className="error-banner">{error}</div> : null}
      <PanelFormActions submit="Crea utente" disabled={saving} onCancel={onClose} />
    </form>
  </SidePanel>;
}
