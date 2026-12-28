import { FormEvent, useState } from "react";
import { Link } from "react-router-dom";

import { backupDownloadUrl, checkBackupFolder, chooseBackupFolder, saveAutomaticBackup } from "../../api/admin";
import Icon from "../../components/ui/Icon";
import { Card } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import SidePanel, { PanelFormActions } from "../../components/ui/SidePanel";
import Switch from "../../components/ui/Switch";
import WarnStrip from "../../components/ui/WarnStrip";
import { errorMessage, formatDateTime } from "../../lib/format";
import type { BackupFolderInfo, BackupListResponse } from "../../types/admin";
import { formatMoment } from "../automation/model";
import { formatSize, formatWhen, plural } from "./model";

const SHOWN = 6;

/**
 * I backup del database: l'ultimo in grande, quanti ne restano nella cartella
 * e lo spazio, l'elenco con la versione che li ha scritti, la cartella nel
 * pannello laterale e i passi del ripristino.
 */
export function BackupTab({ data, onChanged, notify }: {
  data: BackupListResponse | null;
  onChanged: () => Promise<void>;
  notify: { done: (message: string) => void; failed: (error: unknown) => void };
}) {
  const [showAll, setShowAll] = useState(false);
  const [choosing, setChoosing] = useState(false);
  if (!data) return null;
  const backups = data.results;
  const latest = backups[0];
  const keep = data.keep_last ?? 14;
  const used = backups.reduce((sum, backup) => sum + backup.size_bytes, 0);
  const folder = data.folder;
  const growth = latest && data.database_bytes != null ? data.database_bytes - latest.size_bytes : null;
  const shown = showAll ? backups : backups.slice(0, SHOWN);
  const hidden = backups.slice(SHOWN);

  return <>
    {folder && !folder.writable ? <WarnStrip tone="loss" items={[<>Nella cartella dei backup non si può scrivere ({folder.problem}): il prossimo backup non riuscirà.</>]}
      action={<button className="button button-small" type="button" onClick={() => setChoosing(true)}>Cambia cartella</button>} /> : null}

    <section className="card backup-hero">
      <div className="backup-latest">
        <span className={`backup-icon${latest ? "" : " backup-icon-missing"}`}><Icon name={latest ? "ok" : "warn"} size={24} /></span>
        <div>
          <span className="label">Ultimo backup</span>
          <div className="figure backup-when">{latest ? formatWhen(latest.created_at) : "nessuno"}</div>
          <span className="small muted">{latest
            ? <>{formatSize(latest.size_bytes)} · copia integra del database (VACUUM INTO){latest.app_version ? <> · versione {latest.app_version}</> : null}</>
            : "Crea il primo con “Crea backup adesso”: è una copia completa, da conservare anche fuori dal server."}</span>
        </div>
      </div>
      <dl className="backup-figures">
        <div>
          <dt className="label">Nella cartella</dt>
          <dd className="figure">{backups.length} di {keep}</dd>
          <dd className="small muted">{backups.length >= keep ? "al prossimo si elimina il più vecchio" : `si tengono gli ultimi ${keep}`}</dd>
        </div>
        <div>
          <dt className="label">Spazio</dt>
          <dd className="figure">{formatSize(used)}</dd>
          <dd className="small muted">{folder?.free_bytes != null ? `su ${formatSize(folder.free_bytes)} liberi` : "spazio libero non disponibile"}</dd>
        </div>
        <div>
          <dt className="label">Database oggi</dt>
          <dd className="figure">{formatSize(data.database_bytes)}</dd>
          <dd className="small muted">{growth == null ? "nessun backup da confrontare"
            : Math.abs(growth) < 50 * 1024 ? "come all'ultimo backup"
            : `${growth > 0 ? "+" : "−"}${formatSize(Math.abs(growth))} dall'ultimo`}</dd>
        </div>
      </dl>
    </section>

    <div className="backup-columns">
      <Card title="Backup nella cartella" className="backup-list"
        aside={<><span className="path figure" title={data.directory}>{data.directory}</span>
          <button className="button button-small button-quiet" type="button" onClick={() => setChoosing(true)}><Icon name="folder" size={12} />Cambia</button></>}>
        {backups.length ? <div className="table-scroll">
          <table className="data-table">
            <thead><tr><th>Creato</th><th className="num">Dimensione</th><th>Versione</th><th><span className="sr-only">Scarica</span></th></tr></thead>
            <tbody>
              {shown.map((backup) => <tr key={backup.filename}>
                <td><b className="figure">{formatDateTime(backup.created_at)}</b><span className="sub figure">{backup.filename}</span></td>
                <td className="num">{formatSize(backup.size_bytes)}</td>
                <td className="figure">{backup.app_version ?? <span className="muted">—</span>}</td>
                <td className="num"><a className="button button-small" href={backupDownloadUrl(backup.filename, backup.directory)} download
                  aria-label={`Scarica il backup del ${formatDateTime(backup.created_at)}`}><Icon name="download" size={12} />Scarica</a></td>
              </tr>)}
            </tbody>
          </table>
        </div> : <p className="muted">Nessun backup in questa cartella.</p>}
        {hidden.length ? <div className="more-row">
          <span>{showAll ? plural(backups.length, "backup", "backup") : `Altri ${plural(hidden.length, "backup", "backup")}, il più vecchio del ${formatDateTime(hidden[hidden.length - 1].created_at).slice(0, 10)}`}</span>
          <button className="button button-small button-quiet" type="button" onClick={() => setShowAll((value) => !value)}>{showAll ? "Mostra meno" : "Mostra tutti"}</button>
        </div> : null}
      </Card>

      <div className="backup-side">
      <AutomaticCard data={data} onChanged={onChanged} notify={notify} />
      <Card title="Ripristinare un backup" className="backup-restore">
        <ol className="steps">
          <li>Ferma l&apos;app e <b>conserva la cartella dei dati attuale</b>.</li>
          <li>Copia il file del backup in una cartella nuova, come database dell&apos;app.</li>
          <li>Avvia una versione dell&apos;app <b>uguale o successiva</b> a quella del backup.</li>
          <li>Controlla accesso, operazioni e totali del Patrimonio.</li>
        </ol>
        <p className="card-note">Gli originali delle importazioni non sono nel backup. Procedura completa nella <Link to="/guide#export-backup">Guida</Link>, alla voce Esporta e conserva i dati.</p>
      </Card>
      </div>
    </div>

    {choosing ? <FolderPanel current={folder ?? null} directory={data.directory} onClose={() => setChoosing(false)} onSaved={async (saved) => {
      setChoosing(false);
      await onChanged();
      notify.done(saved.default ? "I backup tornano nella cartella predefinita." : `I backup vanno ora in ${saved.directory}.`);
    }} /> : null}
  </>;
}

/**
 * Il backup automatico: un appuntamento delle Automazioni, spento di default,
 * nella stessa cartella e con la stessa conservazione. Salva subito.
 */
function AutomaticCard({ data, onChanged, notify }: {
  data: BackupListResponse;
  onChanged: () => Promise<void>;
  notify: { done: (message: string) => void; failed: (error: unknown) => void };
}) {
  const automatic = data.automatic;
  const [time, setTime] = useState(automatic?.time ?? "03:00");
  const [busy, setBusy] = useState(false);
  if (!automatic) return null;
  const keep = data.keep_last ?? 14;

  async function store(enabled: boolean, at: string) {
    setBusy(true);
    try {
      const saved = await saveAutomaticBackup(enabled, at);
      await onChanged();
      notify.done(saved.enabled ? `Backup automatico acceso: ogni giorno alle ${saved.time}.` : "Backup automatico spento.");
    } catch (failure) {
      setTime(automatic!.time);
      notify.failed(failure);
    } finally {
      setBusy(false);
    }
  }

  const failed = automatic.last_status === "error";
  return <Card title="Backup automatico" className="backup-automatic"
    aside={<Pill tone={automatic.enabled ? failed ? "loss" : "measured" : "neutral"}>{automatic.enabled ? failed ? "non riuscito" : "acceso" : "spento"}</Pill>}>
    <div className="opt-list">
      <div className="opt">
        <b className="backup-automatic-time">Ogni giorno alle
          <input type="time" className="figure" aria-label="Ora del backup automatico" value={time} disabled={busy} required
            onChange={(event) => setTime(event.target.value)}
            onBlur={() => { if (time && time !== automatic.time && automatic.enabled) void store(true, time); }} /></b>
        <small>Nella stessa cartella, con la stessa conservazione (ultimi {keep}). Un errore compare in Diagnostica e nel “Da fare”.</small>
        <Switch checked={automatic.enabled} disabled={busy || !time} onChange={(checked) => void store(checked, time)}>
          <span className="sr-only">Backup automatico</span></Switch>
      </div>
    </div>
    <p className="card-note">
      {automatic.last_at
        ? <>Ultimo: {formatWhen(automatic.last_at)}, {failed ? <span className="loss">{automatic.last_message ?? "non riuscito"}</span> : "riuscito"}. </>
        : null}
      {automatic.enabled && automatic.next_at ? <>Prossimo: {formatMoment(automatic.next_at)}. </> : null}
      L&apos;ora è nel fuso delle <Link to="/automation">Automazioni</Link> ({automatic.timezone}). Sul Raspberry c&apos;è già il backup notturno di systemd: questo serve a Docker o a un NAS senza timer.
    </p>
  </Card>;
}

function FolderPanel({ current, directory, onClose, onSaved }: {
  current: BackupFolderInfo | null;
  directory: string;
  onClose: () => void;
  onSaved: (folder: BackupFolderInfo) => Promise<void>;
}) {
  const [path, setPath] = useState(current?.default ? "" : directory);
  const [checked, setChecked] = useState<BackupFolderInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function verify() {
    setBusy(true);
    setError("");
    try {
      setChecked(await checkBackupFolder(path.trim() || null));
    } catch (currentError) {
      setChecked(null);
      setError(errorMessage(currentError));
    } finally {
      setBusy(false);
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await onSaved(await chooseBackupFolder(path.trim() || null));
    } catch (currentError) {
      setError(errorMessage(currentError));
      setBusy(false);
    }
  }

  return <SidePanel title="Cartella dei backup" onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit}>
      <label className="field-stack compact-field">
        <span>Cartella sul server</span>
        <input value={path} spellCheck={false} placeholder="Vuota: la cartella predefinita, data/backups"
          onChange={(event) => { setPath(event.target.value); setChecked(null); }} />
        <small className="field-hint">Un percorso assoluto del server. In Docker o su un NAS dev&apos;essere una cartella montata e scrivibile dal container.</small>
      </label>
      <div>
        <button className="button button-small" type="button" disabled={busy} onClick={() => void verify()}>Verifica la scrittura</button>
      </div>
      {checked ? <div className={`folder-check ${checked.writable ? "folder-check-ok" : "folder-check-ko"}`} role="status">
        <Icon name={checked.writable ? "ok" : "x"} />
        <span>{checked.writable
          ? <>Si può scrivere in <b className="figure">{checked.directory}</b>{checked.free_bytes != null ? <>: {formatSize(checked.free_bytes)} liberi</> : null}.</>
          : <>In <b className="figure">{checked.directory}</b> non si può scrivere: {checked.problem}.</>}</span>
      </div> : null}
      <p className="panel-note">Vale per tutti i backup che seguono. Quelli già fatti restano nella cartella di prima.</p>
      {error ? <div className="error-banner">{error}</div> : null}
      <PanelFormActions submit="Usa questa cartella" disabled={busy} onCancel={onClose} />
    </form>
  </SidePanel>;
}
