import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";

import { createApiToken, listApiTokens, pauseAllApiTokens, revokeApiToken, setApiTokenAccess } from "../api/auth";
import { useAuth } from "../auth/AuthContext";
import { effectiveAccess, groupActivity, openUntilLabel } from "../lib/assistantAccess";
import { copyText } from "../lib/clipboard";
import { errorMessage, formatDateTime, plural } from "../lib/format";
import type {
  ApiAccessChoice,
  ApiTokenAccess,
  ApiTokenActivity,
  ApiTokenArea,
  ApiTokenInfo,
  ApiTokenListResponse,
  AuthUser
} from "../types/auth";
import { initials, profileLabel } from "./ProfileMenu";
import Icon from "./ui/Icon";
import { Card } from "./ui/Layout";
import { Pill, type PillTone } from "./ui/Pill";
import SidePanel, { PanelFormActions } from "./ui/SidePanel";
import Switch from "./ui/Switch";

export const STATE: Record<ApiTokenInfo["state"], { label: string; tone: PillTone }> = {
  active: { label: "attivo", tone: "measured" },
  expired: { label: "scaduto", tone: "neutral" },
  revoked: { label: "revocato", tone: "loss" },
};

const AREAS: { id: ApiTokenArea; label: string; hint: string }[] = [
  { id: "patrimonio", label: "Patrimonio", hint: "conti, portafogli, movimenti, storico" },
  { id: "import", label: "Import", hint: "documenti dei broker e righe da confermare" },
  { id: "strumenti", label: "Strumenti", hint: "schede, prezzi, cambi, watchlist" },
  { id: "analisi", label: "Analisi", hint: "obiettivi, modelli, costruzione, fattori, confronti" },
  { id: "fisco", label: "Fisco", hint: "zainetto e addebiti fiscali" },
  { id: "cripto", label: "Cripto", hint: "venue, saldi, registro, fisco delle cripto" },
];
/** Fuori dalla griglia: si apre con un interruttore, solo in lettura e con i permessi da amministratore. */
const DIAGNOSTICS = { id: "diagnostica", label: "Diagnostica", hint: "registro di errori e avvisi" } as const;
const ALL_AREAS = [...AREAS, DIAGNOSTICS];
const AREA_LABEL = Object.fromEntries(ALL_AREAS.map((area) => [area.id, area.label])) as Record<ApiTokenArea, string>;

const OPEN_CHOICES: { id: ApiAccessChoice; label: string }[] = [
  { id: "1h", label: "1 ora" },
  { id: "2h", label: "2 ore" },
  { id: "4h", label: "4 ore" },
  { id: "always", label: "senza scadenza" },
];

/** Ogni quanto si ricontrollano le aperture a tempo: si richiudono da sole. */
const TICK_MS = 30_000;

const NEVER = [
  "password e sessioni", "altri token", "utenti", "profili gestiti: crearli o cancellarli",
  "backup e ripristino", "impostazioni da amministratore", "debug e prove della diagnostica",
  "chiavi degli exchange", "sessione Morningstar",
];

function remaining(openUntil: string, now: Date): string {
  const minutes = Math.max(0, Math.round((new Date(openUntil).getTime() - now.getTime()) / 60_000));
  if (minutes >= 48 * 60) return `ancora ${Math.round(minutes / 1440)} giorni`;
  if (minutes >= 60) return `ancora ${Math.floor(minutes / 60)} h${minutes % 60 ? ` ${minutes % 60} min` : ""}`;
  return `ancora ${minutes} min`;
}

/** Accesso per l'assistente: riassunto in alto, token (ciascuno con la sua apertura) sotto, registro in fondo. */
export default function ApiTokensCard() {
  const { user, managedProfiles, setAssistantAccess } = useAuth();
  const [data, setData] = useState<ApiTokenListResponse | null>(null);
  const [creating, setCreating] = useState(false);
  const [revealed, setRevealed] = useState<{ token: string; item: ApiTokenInfo } | null>(null);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const next = await listApiTokens();
      setData(next);
      setAssistantAccess(next.access);
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }, [setAssistantAccess]);

  useEffect(() => {
    void load();
  }, [load]);

  const [now, setNow] = useState(() => new Date());
  const anyTimed = Boolean(data?.results.some((row) => row.state === "active" && row.access.state === "timed"));
  useEffect(() => {
    if (!anyTimed) return undefined;
    const timer = window.setInterval(() => setNow(new Date()), TICK_MS);
    return () => window.clearInterval(timer);
  }, [anyTimed]);

  /** Apre o mette in pausa un token (tokenId) o mette in pausa tutti (null); poi rilegge. */
  async function changeAccess(tokenId: string | null, choice: ApiAccessChoice | null) {
    setBusy(true);
    setError("");
    try {
      if (tokenId) await setApiTokenAccess(tokenId, choice);
      else await pauseAllApiTokens();
      setNow(new Date());
      await load();
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setBusy(false);
    }
  }

  async function revoke(token: ApiTokenInfo) {
    setBusy(true);
    setError("");
    try {
      await revokeApiToken(token.id);
      if (revealed?.item.id === token.id) setRevealed(null);
      await load();
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setBusy(false);
    }
  }

  async function copy(token: string) {
    if (await copyText(token)) setCopied(true);
    else setError("Copia non riuscita: seleziona il testo e copialo a mano.");
  }

  if (!user) return null;
  const rows = data?.results ?? [];
  const active = rows.filter((row) => row.state === "active").length;
  const modes = rows.filter((row) => row.state === "active").map((row) => effectiveAccess(row.access, now));
  const openCount = modes.filter((mode) => mode !== "paused").length;
  const summaryMode = modes.includes("open") ? "open" : openCount ? "timed" : "paused";
  const activityCount = data?.activity.length ?? 0;

  return <>
    <Card title="Accesso per l'assistente" aside="ogni token si apre da solo" id="assistente">
      <p className="card-note token-lead">
        L&apos;assistente lavora sull&apos;app da fuori dal browser, con un token. Ogni token funziona solo
        mentre è aperto: lo apri nella tabella sotto, per 1, 2 o 4 ore o senza scadenza. In pausa il token
        non funziona, ma non viene revocato. Un token nuovo nasce in pausa.
        {user.role !== "admin" ? <> L&apos;utente principale può metterlo in pausa e revocare i token,
          non leggere i tuoi dati con essi.</> : null}
      </p>
      {error ? <div className="error-banner">{error}</div> : null}
      {data ? <AccessSummary mode={summaryMode} openCount={openCount} busy={busy} onPauseAll={() => changeAccess(null, null)} /> : null}
    </Card>

    <Card title="Token" aside={data ? `${active} ${active === 1 ? "attivo" : "attivi"} · al massimo ${data.max_active}` : null}>
      {revealed ? <div className="token-reveal" role="status">
        <span className="label">Token «{revealed.item.name}»: copialo ora, non si potrà rivedere</span>
        <div className="token-reveal-row">
          <code className="figure">{revealed.token}</code>
          <button className="button button-small" type="button" onClick={() => void copy(revealed.token)}>
            <Icon name={copied ? "ok" : "file"} />{copied ? "Copiato" : "Copia"}
          </button>
          <button className="button button-small" type="button" onClick={() => setRevealed(null)}>Fatto</button>
        </div>
        <span className="token-reveal-summary">
          Lavora su {subjectLabel(revealed.item, user)} · {areaSummary(revealed.item.areas)}
        </span>
      </div> : null}
      {rows.length ? <div className="table-scroll">
        <table className="data-table token-table">
          <thead>
            <tr><th>Token</th><th>Accesso</th><th>Lavora su</th><th>Aree</th><th>Permessi in più</th><th>Ultimo uso</th><th>Scade</th><th><span className="sr-only">Azioni</span></th></tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const off = row.state !== "active";
              const managed = row.subject_user_id !== user.id;
              return <tr key={row.id} className={off ? "off" : ""}>
                <td><b>{row.name}</b> <Pill tone={STATE[row.state].tone}>{STATE[row.state].label}</Pill>
                  <span className="sub figure">{row.id}</span></td>
                <td>{off ? <span className="token-muted">—</span>
                  : <TokenAccess token={row} now={now} busy={busy} onChange={(choice) => changeAccess(row.id, choice)} />}</td>
                <td><span className="token-subject">
                  <span className={`avatar avatar-small${managed ? " avatar-acting" : ""}`} aria-hidden="true">
                    {managed ? initialsOf(row) : initials(user)}
                  </span>{managed ? subjectLabel(row, user) : "I miei dati"}
                </span></td>
                <td><AreaChips areas={row.areas} /></td>
                <td><PermissionChips token={row} /></td>
                <td className="figure">{row.last_used_at ? formatDateTime(row.last_used_at) : "mai"}</td>
                <td className="figure">{row.revoked_at ? `revocato il ${formatDateTime(row.revoked_at)}` : formatDateTime(row.expires_at)}</td>
                <td className="num">
                  {!off ? <button className="button button-small" type="button" disabled={busy}
                    aria-label={`Revoca il token ${row.name}`} onClick={() => void revoke(row)}>Revoca</button> : null}
                </td>
              </tr>;
            })}
          </tbody>
        </table>
      </div> : <p className="card-note">Nessun token: creane uno per far lavorare l&apos;assistente sull&apos;app.</p>}
      <div className="token-legend">
        <span><span className="token-area write"><Icon name="edit" size={11} />Area</span>lettura e scrittura</span>
        <span><span className="token-area read">Area</span>sola lettura</span>
        <span>Un&apos;area che manca non si apre.</span>
      </div>
      <div className="more-row">
        <span>Il token si mostra una volta sola: conservalo in un file fuori dal codice, non incollarlo in chat.</span>
        <button className="button button-small" type="button" onClick={() => setCreating(true)}><Icon name="plus" />Nuovo token</button>
      </div>
      <details className="token-never">
        <summary>Cosa non si apre mai con un token</summary>
        <div className="token-never-list">{NEVER.map((item) => <span key={item}>{item}</span>)}</div>
      </details>
    </Card>

    {/* Chiuso di default, come quello degli altri utenti in Utenti: e' lungo e si consulta di rado. */}
    <details className="card fold token-log-card">
      <summary><h2>Registro</h2>
        <span className="fold-aside">{activityCount ? plural(activityCount, "voce", "voci") : "vuoto"} · scritture, backup e richieste rifiutate · ultimi 30 giorni</span></summary>
      <div className="fold-body">
        <ActivityTable rows={data?.activity ?? []} />
        <div className="more-row"><span>Le letture riuscite non si annotano: aggiornano solo «ultimo uso».</span></div>
      </div>
    </details>

    {creating && data ? <CreatePanel user={user} profiles={managedProfiles} data={data}
      onClose={() => setCreating(false)} onCreated={async (created) => {
        setCreating(false);
        setCopied(false);
        setRevealed(created);
        await load();
      }} /> : null}
  </>;
}

/** Quanti token sono aperti e, se ce n'è uno, la pausa per tutti con un clic. */
function AccessSummary({ mode, openCount, busy, onPauseAll }: {
  mode: ApiTokenInfo["access"]["state"];
  openCount: number;
  busy: boolean;
  onPauseAll: () => Promise<void>;
}) {
  return <div className="assistant-access" data-mode={mode}>
    <div className="assistant-access-state">
      <span className="assistant-access-icon"><Icon name={mode === "paused" ? "lock" : mode === "open" ? "warn" : "clock"} size={24} /></span>
      <div>
        <span className="label">Stato</span>
        <div className="assistant-access-big">{openCount
          ? `${openCount} ${openCount === 1 ? "token aperto" : "token aperti"}`
          : "Tutti i token in pausa"}</div>
        <div className="assistant-access-sub">{openCount
          ? mode === "open"
            ? "Almeno uno è senza scadenza: ricordati di rimetterlo in pausa alla fine."
            : "Gli altri token restano in pausa. Un'apertura a tempo si richiude da sola."
          : "Nessun token funziona: le richieste ricevono «token in pausa». I token restano validi."}</div>
      </div>
    </div>
    {openCount ? <div className="assistant-access-ctrl">
      <div className="row">
        <button className="button" type="button" disabled={busy} onClick={() => void onPauseAll()}>
          <Icon name="lock" />Metti tutto in pausa
        </button>
      </div>
    </div> : null}
  </div>;
}

/** L'apertura di un token attivo: stato e scelte (1, 2, 4 ore, senza scadenza), più la pausa. */
function TokenAccess({ token, now, busy, onChange }: {
  token: ApiTokenInfo;
  now: Date;
  busy: boolean;
  onChange: (choice: ApiAccessChoice | null) => Promise<void>;
}) {
  const mode = effectiveAccess(token.access, now);
  const until = mode === "timed" ? token.access.open_until ?? "" : "";
  return <div className="token-access">
    <span className={`assistant-mini ${mode}`}>
      <Icon name={mode === "paused" ? "lock" : mode === "open" ? "warn" : "clock"} size={14} />
      {mode === "paused" ? "In pausa" : mode === "open" ? "Senza scadenza" : `Aperto ${openUntilLabel(until, now)}`}
    </span>
    {mode === "timed" ? <span className="sub">{remaining(until, now)}</span> : null}
    <div className="token-access-ctrl">
      <div className="segmented segmented-small" role="group" aria-label={`Apri il token ${token.name} per`}>
        {OPEN_CHOICES.map((choice) => {
          const pressed = choice.id === "always" && mode === "open";
          return <button key={choice.id} type="button" className={pressed ? "active" : ""} aria-pressed={pressed}
            disabled={busy} onClick={() => void onChange(choice.id)}>{choice.label}</button>;
        })}
      </div>
      {mode !== "paused" ? <button className="button button-small" type="button" disabled={busy}
        aria-label={`Metti in pausa il token ${token.name}`} onClick={() => void onChange(null)}>
        <Icon name="lock" />Pausa
      </button> : null}
    </div>
  </div>;
}

export function AreaChips({ areas }: { areas: ApiTokenInfo["areas"] }) {
  return <div className="token-areas">
    {ALL_AREAS.filter((area) => areas[area.id]).map((area) => <span key={area.id} className={`token-area ${areas[area.id]}`}>
      {areas[area.id] === "write" ? <Icon name="edit" size={11} /> : null}{area.label}
    </span>)}
  </div>;
}

export function PermissionChips({ token }: { token: ApiTokenInfo }) {
  const chips: [string, PillTone][] = [];
  if (token.admin_rights) chips.push(["amministratore", "estimate"]);
  if (token.can_delete) chips.push(["può cancellare", "loss"]);
  if (!token.mask_identifiers) chips.push(["identificativi in chiaro", "info"]);
  if (!chips.length) return <span className="token-muted">nessuno</span>;
  return <div className="token-perms">{chips.map(([label, tone]) => <Pill key={label} tone={tone} plain>{label}</Pill>)}</div>;
}

/** Il registro; senza percorsi (path null) nella vista dell'amministratore. */
export function ActivityTable({ rows }: { rows: ApiTokenActivity[] }) {
  if (!rows.length) return <p className="card-note">Nessuna scrittura né richiesta rifiutata negli ultimi 30 giorni.</p>;
  const withPath = rows.some((row) => row.path !== null);
  return <div className="table-scroll">
    <table className="data-table token-log">
      <thead><tr><th>Quando</th><th>Token</th><th>Area</th><th>{withPath ? "Richiesta" : "Metodo"}</th><th className="num">Esito</th></tr></thead>
      <tbody>
        {groupActivity(rows).map((row, index) => row.kind === "backup"
          ? <tr key={`${row.at}-${index}`} className="sys">
            <td className="figure">{formatDateTime(row.at)}</td>
            <td colSpan={4}><Icon name="db" size={12} /> {row.reason}{row.status >= 400 ? "" : ": riuscito"} <span className="token-muted">· {row.token_name}</span></td>
          </tr>
          : <tr key={`${row.at}-${index}`}>
            <td className="figure">{formatDateTime(row.at)}</td>
            <td>{row.token_name}</td>
            <td>{row.area ? <span className="token-area read">{AREA_LABEL[row.area] ?? row.area}</span> : <span className="token-muted">—</span>}</td>
            <td className="figure token-request">{row.method}{row.path ? ` ${row.path}` : ""}
              {row.count > 1 ? <span className="token-count" title={`${row.count} richieste uguali nello stesso minuto`}>×{row.count}</span> : null}</td>
            <td className="num">
              <span className={`token-status ${row.status < 400 ? "ok" : "no"}`}>{row.status}</span>
              {row.reason ? <span className="sub">{row.reason}</span> : null}
            </td>
          </tr>)}
      </tbody>
    </table>
  </div>;
}

function subjectLabel(token: ApiTokenInfo, user: AuthUser): string {
  if (token.subject_user_id === user.id) return "I miei dati";
  return token.subject_display_name || token.subject_username || "profilo gestito";
}

function initialsOf(token: ApiTokenInfo): string {
  const label = token.subject_display_name || token.subject_username || "?";
  const words = label.trim().split(/\s+/).filter(Boolean);
  return (words.length > 1 ? words[0][0] + words[words.length - 1][0] : label.slice(0, 2)).toUpperCase();
}

function areaSummary(areas: ApiTokenInfo["areas"]): string {
  const parts = ALL_AREAS.filter((area) => areas[area.id])
    .map((area) => area.label + (areas[area.id] === "read" ? " (lettura)" : ""));
  return parts.join(", ") || "nessuna area";
}

type Draft = Partial<Record<ApiTokenArea, ApiTokenAccess>>;

function CreatePanel({ user, profiles, data, onClose, onCreated }: {
  user: AuthUser;
  profiles: AuthUser[];
  data: ApiTokenListResponse;
  onClose: () => void;
  onCreated: (created: { token: string; item: ApiTokenInfo }) => Promise<void>;
}) {
  const proposed = useMemo(() => Object.fromEntries(data.areas.map((area) => [area.id, area.default])) as Draft, [data.areas]);
  const [name, setName] = useState("Claude");
  const [subjectId, setSubjectId] = useState(user.id);
  const [areas, setAreas] = useState<Draft>(proposed);
  const [adminRights, setAdminRights] = useState(false);
  const [readDiagnostics, setReadDiagnostics] = useState(false);
  const [canDelete, setCanDelete] = useState(false);
  const [clearIdentifiers, setClearIdentifiers] = useState(false);
  const allows = data.allows;
  const [days, setDays] = useState(30);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const subjects = [user, ...profiles.filter((profile) => profile.is_active)];
  const subject = subjects.find((item) => item.id === subjectId) ?? user;
  const managed = subject.id !== user.id;
  const cryptoOff = !subject.crypto_enabled;
  const admin = allows.admin_rights && !managed && adminRights;
  const chosen: Draft = Object.fromEntries(Object.entries(areas)
    .filter(([area, access]) => access && area !== DIAGNOSTICS.id && !(area === "cripto" && cryptoOff))) as Draft;
  if (admin && readDiagnostics) chosen[DIAGNOSTICS.id] = "read";

  function preset(kind: "proposed" | "read" | "none") {
    if (kind === "proposed") setAreas(proposed);
    else setAreas(Object.fromEntries(AREAS.map((area) => [area.id, kind === "read" ? "read" : undefined])) as Draft);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      const created = await createApiToken({
        name: name.trim(),
        days,
        areas: chosen,
        subject_user_id: managed ? subject.id : null,
        can_delete: allows.can_delete && canDelete,
        admin_rights: admin,
        mask_identifiers: !clearIdentifiers,
      });
      await onCreated(created);
    } catch (currentError) {
      setError(errorMessage(currentError));
      setSaving(false);
    }
  }

  return <SidePanel title="Nuovo token" onClose={onClose} focusField>
    <form className="panel-form token-form" onSubmit={submit}>
      <label className="field-stack compact-field">
        <span>Nome</span>
        <input value={name} maxLength={60} onChange={(event) => setName(event.target.value)} />
        <small>Per riconoscerlo nel registro.</small>
      </label>

      <fieldset className="token-section">
        <legend>Lavora su <span className="aside">non si cambia dopo</span></legend>
        <div className="token-subjects">
          {subjects.map((item) => {
            const isMe = item.id === user.id;
            return <label key={item.id}>
              <input type="radio" name="token-subject" value={item.id} checked={subjectId === item.id}
                onChange={() => setSubjectId(item.id)} />
              <span className={`avatar avatar-small${isMe ? "" : " avatar-acting"}`} aria-hidden="true">{initials(item)}</span>
              <span>{isMe ? "I miei dati" : profileLabel(item)}<small>{isMe ? profileLabel(item) : "profilo gestito"}</small></span>
            </label>;
          })}
        </div>
      </fieldset>

      <fieldset className="token-section">
        <legend>Aree</legend>
        <div className="token-presets">Imposta
          <button className="button button-small button-quiet" type="button" onClick={() => preset("proposed")}>come proposto</button>
          <button className="button button-small button-quiet" type="button" onClick={() => preset("read")}>tutto in lettura</button>
          <button className="button button-small button-quiet" type="button" onClick={() => preset("none")}>niente</button>
        </div>
        <div className="token-area-grid">
          {AREAS.map((area) => {
            const disabled = area.id === "cripto" && cryptoOff;
            const value = disabled ? undefined : areas[area.id];
            return <div key={area.id} className={`token-area-row${disabled ? " disabled" : ""}`}>
              <b>{area.label}</b>
              <small>{disabled ? `Cripto spenta per ${managed ? profileLabel(subject) : "te"}` : area.hint}{area.id === "fisco" ? " · proposta: sola lettura" : ""}</small>
              <div className="segmented segmented-small" role="group" aria-label={area.label}>
                {([[undefined, "no"], ["read", "lettura"], ["write", "scrittura"]] as const).map(([access, label]) =>
                  <button key={label} type="button" className={value === access ? "active" : ""} aria-pressed={value === access}
                    disabled={disabled} onClick={() => setAreas((current) => ({ ...current, [area.id]: access }))}>{label}</button>)}
              </div>
            </div>;
          })}
        </div>
        <small className="panel-note">Lettura comprende i calcoli che non salvano niente, come i confronti e le anteprime; scrittura comprende la lettura.</small>
      </fieldset>

      <fieldset className="token-section">
        <legend>Permessi in più</legend>
        {allows.admin_rights ? <Switch checked={!managed && adminRights} onChange={setAdminRights} disabled={managed}>
          <span className="switch-text">Permessi da amministratore<span className="sub">{managed
            ? "Solo per un token sui tuoi dati: su un profilo gestito il token agisce da utente normale."
            : "Prezzi e schede condivise, marcature degli asset, import del registro delle cripto."}</span></span>
        </Switch> : null}
        {allows.admin_rights ? <Switch checked={admin && readDiagnostics} onChange={setReadDiagnostics} disabled={!admin}>
          <span className="switch-text">Legge la diagnostica<span className="sub">{admin
            ? "Errori e avvisi di tutta l'app, in sola lettura: all'assistente servono per trovare e correggere i problemi."
            : "Richiede i permessi da amministratore, su un token sui tuoi dati."}</span></span>
        </Switch> : null}
        <Switch checked={allows.can_delete && canDelete} onChange={setCanDelete} disabled={!allows.can_delete}>
          <span className="switch-text">Può cancellare<span className="sub">{allows.can_delete
            ? "Eliminare, annullare un'importazione, togliere un'operazione. Spento, queste richieste sono rifiutate."
            : "Non hai il permesso di cancellare: lo concede l'utente principale in Utenti e profili. Senza, il token non elimina e non annulla importazioni."}</span></span>
        </Switch>
        <Switch checked={clearIdentifiers} onChange={setClearIdentifiers}>
          <span className="switch-text">Identificativi in chiaro<span className="sub">Spento, indirizzi dei wallet, xpub, hash delle transazioni e IP arrivano accorciati (bc1q…7f3a). Le scritture non cambiano.</span></span>
        </Switch>
      </fieldset>

      <fieldset className="token-section">
        <legend>Durata del token</legend>
        <div className="segmented" role="group" aria-label="Durata">
          {data.durations.map((value) => <button key={value} type="button" className={days === value ? "active" : ""}
            aria-pressed={days === value} onClick={() => setDays(value)}>{value} giorni</button>)}
        </div>
        <p className="panel-note">È la vita del token. Il token nasce <b>in pausa</b>: funziona dopo che lo
          apri dalla tabella dei token, per 1, 2 o 4 ore o senza scadenza.</p>
      </fieldset>

      {error ? <div className="error-banner">{error}</div> : null}
      <PanelFormActions submit="Crea token" disabled={saving || !name.trim() || !Object.keys(chosen).length} onCancel={onClose} />
    </form>
  </SidePanel>;
}
