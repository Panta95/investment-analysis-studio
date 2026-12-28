import { FormEvent, useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

import { createManagedProfile, deleteManagedProfile, managedProfilesOverview, renameManagedProfile } from "../../api/auth";
import { useAuth } from "../../auth/AuthContext";
import { useConfirm } from "../../components/ConfirmDialog";
import { initials, profileLabel } from "../../components/ProfileMenu";
import Icon from "../../components/ui/Icon";
import { MoreMenu } from "../../components/ui/Menu";
import { Pill } from "../../components/ui/Pill";
import SidePanel from "../../components/ui/SidePanel";
import { errorMessage, formatCurrency, formatDate, formatDateTime } from "../../lib/format";
import type { AuthUser, ManagedProfileOverview } from "../../types/auth";
import { plural } from "./model";

type Notify = { done: (message: string) => void; failed: (error: unknown) => void };

/** Come si segue la persona: con gli stati del Piano, con le operazioni o ancora niente. */
function planStatus(item: ManagedProfileOverview): string {
  if (item.state_count) {
    const last = item.last_state_as_of ? `, l'ultimo al ${formatDate(item.last_state_as_of).slice(0, 5)}` : "";
    return `${plural(item.state_count, "stato del piano", "stati del piano")}${last}`;
  }
  if (item.portfolio_count) return "gestione con le operazioni";
  if (item.account_count) return "solo conti, ancora nessun portafoglio";
  return "ancora nessun dato";
}

/**
 * Le persone di cui l'amministratore cura i dati, in card: patrimonio, conti,
 * portafogli e Piano, con "Lavora per" in evidenza. Rinomina ed elimina nel ⋯.
 */
export function PeopleCards({ creating, onCloseCreate, onCreate, notify }: {
  creating: boolean;
  onCloseCreate: () => void;
  onCreate: () => void;
  notify: Notify;
}) {
  const { actingAs, actAs, refresh } = useAuth();
  const confirm = useConfirm();
  const navigate = useNavigate();
  const [items, setItems] = useState<ManagedProfileOverview[] | null>(null);
  const [renaming, setRenaming] = useState<AuthUser | null>(null);

  const load = useCallback(async () => {
    try {
      setItems((await managedProfilesOverview()).results);
    } catch (error) {
      notify.failed(error);
    }
  }, [notify]);

  useEffect(() => { void load(); }, [load]);

  async function changed(message: string) {
    await refresh();
    await load();
    notify.done(message);
  }

  async function remove(profile: AuthUser) {
    const name = profileLabel(profile);
    const ok = await confirm({
      title: "Elimina la persona",
      message: `Eliminare definitivamente ${name}? Si eliminano anche i suoi conti, portafogli, operazioni, obiettivi e stati del Piano. Fai prima un backup.`,
      confirmLabel: "Elimina",
      danger: true
    });
    if (!ok) return;
    try {
      await deleteManagedProfile(profile.id);
      await changed(`Persona eliminata: ${name}.`);
    } catch (error) {
      notify.failed(error);
    }
  }

  async function workFor(profile: AuthUser) {
    try {
      await actAs(profile.id);
      navigate("/wealth");
    } catch (error) {
      notify.failed(error);
    }
  }

  return <>
    <p className="tab-lead">Persone di cui curi i dati senza che accedano all&apos;app. Lavorando per una di loro, conti, portafogli e obiettivi sono i suoi: lo ricordano l&apos;avatar ambra e una striscia sotto la testata.</p>
    <div className="person-cards">
      {(items ?? []).map((item) => {
        const profile = item.profile;
        const name = profileLabel(profile);
        const acting = actingAs?.id === profile.id;
        return <article key={profile.id} className="card person-card" aria-label={name}>
          <div className="person-top">
            <span className="avatar avatar-medium avatar-acting" aria-hidden="true">{initials(profile)}</span>
            <div>
              <h2>{name}</h2>
              <span className="small muted">gestita dal {formatDateTime(profile.created_at).slice(0, 10)}</span>
            </div>
            <MoreMenu label={`Azioni su ${name}`} items={[
              { label: "Rinomina", onSelect: () => setRenaming(profile) },
              { label: "Elimina la persona", hint: "Con conti, portafogli, operazioni e obiettivi. Fai prima un backup", danger: true, separated: true, onSelect: () => void remove(profile) }
            ]} />
          </div>
          <dl className="person-figures">
            <div><dt className="label">Patrimonio</dt><dd className="figure">{formatCurrency(item.total_wealth)}</dd></div>
            <div><dt className="label">Conti</dt><dd className="figure">{item.account_count}</dd></div>
            <div><dt className="label">Portafogli</dt><dd className="figure">{item.portfolio_count}</dd></div>
          </dl>
          <div className="person-foot">
            <span className="small muted">{planStatus(item)}</span>
            {acting ? <Pill tone="estimate">ci stai lavorando</Pill>
              : <button className="button button-small button-primary" type="button" onClick={() => void workFor(profile)}>Lavora per {name.split(/\s+/)[0]}</button>}
          </div>
        </article>;
      })}
      <button className="new-card" type="button" onClick={onCreate}>
        <Icon name="plus" size={20} />Nuova persona<span className="small">Solo il nome: non ha accesso all&apos;app</span>
      </button>
    </div>
    {creating ? <NamePanel title="Nuova persona" submitLabel="Crea la persona" onClose={onCloseCreate}
      onSubmit={async (name) => { await createManagedProfile(name); onCloseCreate(); await changed(`Nuova persona gestita: ${name}.`); }} /> : null}
    {renaming ? <NamePanel title={`Rinomina ${profileLabel(renaming)}`} submitLabel="Salva" initial={renaming.display_name ?? ""} onClose={() => setRenaming(null)}
      onSubmit={async (name) => { await renameManagedProfile(renaming.id, name); setRenaming(null); await changed("Persona rinominata."); }} /> : null}
  </>;
}

function NamePanel({ title, submitLabel, initial = "", onClose, onSubmit }: {
  title: string;
  submitLabel: string;
  initial?: string;
  onClose: () => void;
  onSubmit: (name: string) => Promise<void>;
}) {
  const [name, setName] = useState(initial);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) { setError("Indica il nome della persona."); return; }
    setSaving(true);
    setError("");
    try {
      await onSubmit(name.trim());
    } catch (currentError) {
      setError(errorMessage(currentError));
      setSaving(false);
    }
  }

  return <SidePanel title={title} onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit}>
      <label className="field-stack compact-field">
        <span>Nome</span>
        <input value={name} maxLength={120} autoComplete="off" placeholder="Es. Mario Rossi" onChange={(event) => setName(event.target.value)} />
      </label>
      <p className="panel-note">Una persona gestita non ha username né password: ne curi tu conti, portafogli e modelli dal menu del profilo, con &quot;Lavori per&quot;.</p>
      {error ? <div className="error-banner">{error}</div> : null}
      <div className="panel-form-actions">
        <button className="button button-primary" type="submit" disabled={saving}>{submitLabel}</button>
        <button className="button button-quiet" type="button" onClick={onClose}>Annulla</button>
      </div>
    </form>
  </SidePanel>;
}
