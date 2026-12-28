import { Link } from "react-router-dom";

import Icon from "../../components/ui/Icon";
import { PageHead } from "../../components/ui/Layout";
import { MoreMenu } from "../../components/ui/Menu";
import { Pill } from "../../components/ui/Pill";
import { GuideHelp } from "../../guide/GuideHelp";
import { formatCurrency, formatDate } from "../../lib/format";
import { needsWork } from "./model";
import type { BrokerImportState } from "./useBrokerImport";

/**
 * La testata dell'importazione: il ritorno alle Operazioni, la bozza aperta, il
 * conto della liquidità e i formati riconosciuti; a destra le importazioni
 * precedenti, la nuova e il menu ⋯ con le eliminazioni. Sotto, i tre passi.
 */
export default function ImportHead({ state, onBatches }: { state: BrokerImportState; onBatches: () => void }) {
  const { portfolioId, name, account, batches, preview, busy, loading } = state;
  const disabled = busy || loading;
  const step = !preview ? 1 : preview.rows.some(needsWork) ? 2 : 3;
  const steps = ["Carica i documenti", "Controlla le righe", "Registra le operazioni"];
  return <>
    <PageHead back={{ to: `/portfolios/real/${portfolioId}?tab=transactions`, label: `${name || "Portafoglio"} · Operazioni` }}
      title="Importa movimenti"
      badges={preview ? <Pill tone="neutral" plain>bozza del {formatDate(preview.created_at.slice(0, 10)).slice(0, 5)}</Pill> : null}
      help={<GuideHelp topic="importazioni" />}
      meta={<>
        {account
          ? <span>Liquidità su <Link to={`/accounts/${account.id}`}>{account.name}</Link> {Object.entries(account.balances).map(([currency, balance], index) => <b key={currency} className="figure import-strong">{index ? " · " : ""}{formatCurrency(balance, currency)}</b>)}</span>
          : <span>Nessun conto collegato: si registrano solo le operazioni del portafoglio</span>}
        <span>Fineco: Excel «Movimenti Dossier Titoli» e contabili PDF</span>
        <span>Directa: note informative PDF</span>
        <span>Zurich: Excel «Storico movimenti» e dettagli eseguito PDF</span>
      </>}
      actions={<>
        <button type="button" className="button" disabled={disabled} onClick={onBatches}>
          <Icon name="history" />Importazioni precedenti{batches.length ? <span className="tab-count">{batches.length}</span> : null}
        </button>
        <button type="button" className="button" disabled={disabled} onClick={() => void state.changeBatch("")}><Icon name="plus" />Nuova importazione</button>
        <MoreMenu label="Altre azioni sull'importazione" items={[
          { label: state.ignoreTransfers ? "Mostra i giri interni fra le escluse" : "Ignora i giri interni fra depositi",
            hint: state.ignoreTransfers ? "ora ignorati in questo portafoglio" : "carico e scarico fra dossier: non si registrano comunque",
            icon: "swap", disabled: disabled || state.ignoreTransfers == null, onSelect: () => void state.toggleIgnoreTransfers() },
          { separated: true,          label: "Elimina questa bozza", hint: "le operazioni già registrate restano", icon: "close", danger: true, disabled: disabled || !preview, onSelect: () => void state.removeDraft() },
          { label: "Svuota tutte le importazioni del portafoglio", hint: "bozze, dati estratti e allegati; non si annulla", danger: true, disabled: disabled || !batches.length, onSelect: () => void state.clearWorkspace() },
          { label: "Svuota i miei documenti", hint: "gli originali di tutte le importazioni, in ogni portafoglio", separated: true, danger: true, disabled, onSelect: () => void state.removeDocument() },
        ]} />
      </>} />
    <ol className="import-steps" aria-label="Passi dell'importazione">
      {steps.map((label, index) => {
        const number = index + 1;
        const status = number < step || (step === 3 && number === 3) ? "done" : number === step ? "now" : "todo";
        return <li key={label} className={`import-step import-step-${status}`} aria-current={status === "now" ? "step" : undefined}>
          <span className="import-step-mark" aria-hidden="true">{status === "done" ? "✓" : number}</span>{label}
        </li>;
      })}
    </ol>
  </>;
}
