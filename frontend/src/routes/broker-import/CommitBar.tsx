import { formatCurrency, formatSignedCurrency, plural } from "../../lib/format";
import type { BrokerImportState } from "./useBrokerImport";

/**
 * La barra fissa in fondo: quante righe sono scelte, come cambia la liquidità
 * del conto, l'effetto fiscale nel pannello laterale e la registrazione.
 */
export default function CommitBar({ state, onTax }: { state: BrokerImportState; onTax: () => void }) {
  const { chosen, inserts, cash, account, busy, dirty, stale } = state;
  const updates = chosen.length - inserts;
  const blocked = !chosen.length || busy || dirty || stale;
  return <div className="draft-bar import-commit-bar" role="region" aria-label="Registrazione">
    <span><b>{plural(chosen.length, "riga selezionata", "righe selezionate")}</b>{chosen.length ? <span className="import-bar-muted"> · {plural(inserts, "nuova", "nuove")}, {plural(updates, "aggiornamento", "aggiornamenti")}</span> : null}</span>
    {cash.map((item, index) => <span key={item.currency}>
      <span className="import-bar-muted">{index ? item.currency : account ? `Liquidità ${account.name}` : "Liquidità"}</span> <b className="figure">{formatSignedCurrency(item.value, item.currency)}</b>
      {account?.balances[item.currency] != null ? <> <span className="import-bar-muted">→ dopo</span> <b className="figure">{formatCurrency(account.balances[item.currency] + item.value, item.currency)}</b></> : null}
    </span>)}
    {dirty ? <span className="import-bar-muted">Salva o annulla le correzioni della riga aperta prima di registrare.</span> : null}
    <div className="draft-bar-actions">
      <button type="button" className="button" disabled={!chosen.length} onClick={onTax}>Effetto fiscale</button>
      <button type="button" className="button button-primary" disabled={blocked} onClick={() => void state.commit()}>
        Registra {chosen.length} {chosen.length === 1 ? "operazione" : "operazioni"}
      </button>
    </div>
  </div>;
}
