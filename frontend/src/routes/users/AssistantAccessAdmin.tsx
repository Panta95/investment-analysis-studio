import { useCallback, useEffect, useState } from "react";

import { listAssistantAccessUsers, pauseUserAssistantAccess, revokeUserApiToken } from "../../api/auth";
import { ActivityTable, AreaChips, PermissionChips, STATE } from "../../components/ApiTokensCard";
import { initials, profileLabel } from "../../components/ProfileMenu";
import Icon from "../../components/ui/Icon";
import { Card } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import { effectiveAccess, openUntilLabel } from "../../lib/assistantAccess";
import { formatDateTime, plural } from "../../lib/format";
import type { AssistantAccessUser, AuthUser, UserAdminRow } from "../../types/auth";

type Notify = { done: (message: string) => void; failed: (error: unknown) => void };

/**
 * L'accesso per l'assistente degli altri utenti: stato, token e registro senza
 * percorsi. L'amministratore mette in pausa e revoca; aprire e creare token lo
 * fa solo l'utente. Lo stato in testa riassume quello dei singoli token.
 */
export function AssistantAccessAdmin({ users, notify }: { users: UserAdminRow[]; notify: Notify }) {
  const [rows, setRows] = useState<AssistantAccessUser[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setRows((await listAssistantAccessUsers()).results);
    } catch (error) {
      notify.failed(error);
    }
  }, [notify]);

  // Gli interruttori della tabella sopra cambiano chi compare qui.
  useEffect(() => {
    void load();
  }, [load, users]);

  async function run(key: string, action: () => Promise<unknown>, done: string) {
    setBusy(key);
    try {
      await action();
      await load();
      notify.done(done);
    } catch (error) {
      notify.failed(error);
    } finally {
      setBusy(null);
    }
  }

  if (!rows || !rows.length) return null;
  return <Card title="Accesso per l'assistente degli altri utenti" aside="i tuoi token sono nel tuo profilo"
    className="assistant-admin-card">
    <p className="card-note token-lead">
      Puoi mettere in pausa i token di un utente e revocarli. Aprirli e crearli lo fa solo lui; con i suoi
      token non leggi i suoi dati.
    </p>
    {rows.map((row) => {
      const name = row.display_name || row.username;
      const person = { display_name: row.display_name, username: row.username } as AuthUser;
      if (!row.enabled) {
        return <div key={row.user_id} className="assistant-user off" data-username={row.username}>
          <div className="assistant-user-top">
            <span className="avatar avatar-small" aria-hidden="true">{initials(person)}</span>
            <h3>{profileLabel(person)}</h3><span className="token-muted">interruttore spento</span>
          </div>
        </div>;
      }
      const mode = effectiveAccess(row.access);
      const active = row.tokens.filter((token) => token.state === "active");
      return <div key={row.user_id} className="assistant-user" data-username={row.username}>
        <div className="assistant-user-top">
          <span className="avatar avatar-small" aria-hidden="true">{initials(person)}</span>
          <h3>{profileLabel(person)}</h3>
          <span className={`assistant-mini ${mode}`}>
            <Icon name={mode === "paused" ? "lock" : mode === "open" ? "warn" : "clock"} size={14} />
            <AccessLabel access={row.access} />
          </span>
          <span className="token-muted">{active.length} {active.length === 1 ? "token attivo" : "token attivi"}</span>
          <div className="assistant-user-end">
            {mode !== "paused" ? <button className="button button-small" type="button" disabled={busy !== null}
              onClick={() => void run(row.user_id, () => pauseUserAssistantAccess(row.user_id), `Token per l'assistente di ${name} in pausa.`)}>
              <Icon name="lock" />Metti tutto in pausa
            </button> : <span className="token-muted">Solo {name} può riaprire i suoi token, dal suo profilo.</span>}
          </div>
        </div>
        {row.tokens.length ? <div className="table-scroll">
          <table className="data-table token-table">
            <thead><tr><th>Token</th><th>Accesso</th><th>Aree</th><th>Permessi in più</th><th>Ultimo uso</th><th>Scade</th><th><span className="sr-only">Azioni</span></th></tr></thead>
            <tbody>
              {row.tokens.map((token) => {
                const off = token.state !== "active";
                return <tr key={token.id} className={off ? "off" : ""}>
                  <td><b>{token.name}</b> <Pill tone={STATE[token.state].tone}>{STATE[token.state].label}</Pill>
                    <span className="sub figure">{token.id}</span></td>
                  <td>{off ? <span className="token-muted">—</span>
                    : <span className={`assistant-mini ${effectiveAccess(token.access)}`}><AccessLabel access={token.access} /></span>}</td>
                  <td><AreaChips areas={token.areas} /></td>
                  <td><PermissionChips token={token} /></td>
                  <td className="figure">{token.last_used_at ? formatDateTime(token.last_used_at) : "mai"}</td>
                  <td className="figure">{token.revoked_at ? `revocato il ${formatDateTime(token.revoked_at)}` : formatDateTime(token.expires_at)}</td>
                  <td className="num">{!off ? <button className="button button-small" type="button" disabled={busy !== null}
                    aria-label={`Revoca il token ${token.name} di ${name}`}
                    onClick={() => void run(token.id, () => revokeUserApiToken(row.user_id, token.id), `Token «${token.name}» di ${name} revocato.`)}>
                    Revoca</button> : null}</td>
                </tr>;
              })}
            </tbody>
          </table>
        </div> : <p className="card-note">Nessun token.</p>}
        {/* Chiuso di default: il registro di un import e' lungo e copre gli altri utenti. */}
        <details className="assistant-log">
          <summary><span className="label">Registro · ultimi 30 giorni</span>
            <span className="token-muted">{row.activity.length ? plural(row.activity.length, "voce", "voci") : "vuoto"}</span></summary>
          <ActivityTable rows={row.activity} />
          <small className="token-muted">Il percorso delle richieste non si mostra: dice su quali dati di {name} ha lavorato.</small>
        </details>
      </div>;
    })}
  </Card>;
}

function AccessLabel({ access }: { access: AssistantAccessUser["access"] }) {
  const mode = effectiveAccess(access);
  return <>
    <Icon name={mode === "paused" ? "lock" : mode === "open" ? "warn" : "clock"} size={14} />
    {mode === "paused" ? "In pausa" : mode === "open" ? "Aperto senza scadenza" : `Aperto ${openUntilLabel(access.open_until ?? "")}`}
  </>;
}
