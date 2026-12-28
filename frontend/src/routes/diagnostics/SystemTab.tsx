import { useState, type ReactNode } from "react";

import { checkCryptoProviders } from "../../api/crypto";
import type { DiagnosticStatus } from "../../api/diagnostics";
import { useAuth } from "../../auth/AuthContext";
import { Pill } from "../../components/ui/Pill";
import { errorMessage, formatInteger } from "../../lib/format";
import type { ProviderCheckReport } from "../../types/crypto";
import { formatMoment } from "../automation/model";
import { formatUptime, PROVIDERS, SESSION_STATES } from "./model";

function Row({ term, children }: { term: string; children: ReactNode }) {
  return <div><dt>{term}</dt><dd>{children}</dd></div>;
}

/**
 * I fornitori della sezione Cripto, provati a richiesta: solo dati pubblici e
 * di nessuno, mai gli indirizzi degli utenti.
 */
function CryptoProvidersCard() {
  const [report, setReport] = useState<ProviderCheckReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function run() {
    setBusy(true);
    setError("");
    try { setReport(await checkCryptoProviders()); } catch (cause) { setError(errorMessage(cause)); } finally { setBusy(false); }
  }
  return <section className="card diag-wide">
    <div className="card-head"><h2>Fornitori cripto</h2>
      <button type="button" className="button" disabled={busy} onClick={() => void run()}>{busy ? "Prova in corso…" : "Prova i fornitori"}</button></div>
    {error ? <div className="error-banner">{error}</div> : null}
    {report ? <div className="table-wrap"><table className="data-table compact-table">
      <thead><tr><th>Fornitore</th><th>Serve per</th><th>Rete</th><th>Esito</th><th className="num">Tempo</th><th>Dettaglio</th></tr></thead>
      <tbody>{report.checks.map((row, index) => <tr key={index}>
        <td>{row.provider ?? <span className="muted">nessuno</span>}</td><td>{row.role}</td><td>{row.network_label ?? ""}</td>
        <td>{row.status === "ok" ? <Pill tone="measured">risponde</Pill> : row.status === "error" ? <Pill tone="loss">fallita</Pill> : <Pill tone="neutral">non disponibile</Pill>}</td>
        <td className="num">{row.ms != null ? `${formatInteger(row.ms)} ms` : ""}</td>
        <td className="small">{row.status === "ok" ? row.detail : row.message}</td>
      </tr>)}</tbody>
    </table></div> : <p className="muted">Una chiamata a ogni fornitore della sezione Cripto: CoinGecko, i server Esplora per Bitcoin, il nodo JSON-RPC e l&apos;indicizzatore di ogni rete EVM. Con dati pubblici, mai gli indirizzi degli utenti.</p>}
    <p className="note">Gli endpoint si cambiano in <code>app.env</code>: <code>BITCOIN_ESPLORA_URLS</code>, <code>EVM_RPC_&lt;RETE&gt;</code>, <code>EVM_INDEXER_&lt;RETE&gt;</code>.</p>
  </section>;
}

/** Il Sistema in due card: l'applicazione e i provider. Non contatta nessuno. */
export function SystemTab({ status }: { status: DiagnosticStatus | null }) {
  const { cryptoEnabled } = useAuth();
  if (!status) return <p className="muted">Caricamento dello stato del sistema…</p>;
  const session = status.morningstar_session;
  const [sessionLabel, sessionTone] = SESSION_STATES[session.status] ?? [session.status, "neutral"];
  const prices = status.morningstar_prices;
  const outcomes = status.providers ?? {};
  return <div className="diag-two">
    <section className="card">
      <div className="card-head"><h2>Applicazione</h2></div>
      <dl className="diag-kv">
        <Row term="Versione"><b>{status.app_version}</b><span className="figure muted">{status.commit?.slice(0, 12) ?? "commit non disponibile"}</span></Row>
        <Row term="Attiva da">{formatUptime(status.uptime_seconds)}</Row>
        <Row term="Ambiente">{status.architecture} · Python {status.python}</Row>
        <Row term="Registri su disco">{status.persistent
          ? <Pill tone="measured">disponibili</Pill>
          : <><Pill tone="loss">non disponibili</Pill><span className="muted">restano gli ultimi 500 eventi in memoria, fino al riavvio</span></>}</Row>
        <Row term="Lettura documenti">pypdf {status.pypdf ?? "assente"} · openpyxl {status.openpyxl ?? "assente"}<span className="muted figure">{status.parser}</span></Row>
      </dl>
    </section>
    <section className="card">
      <div className="card-head"><h2>Provider</h2></div>
      <dl className="diag-kv">
        <Row term="mstarpy">{status.mstarpy ?? <Pill tone="loss">assente</Pill>}</Row>
        <Row term="Sessione Morningstar"><Pill tone={sessionTone}>{sessionLabel}</Pill>
          {session.age_hours != null ? <span className="muted">salvata {session.age_hours} ore fa</span> : null}</Row>
        <Row term="Download prezzi Morningstar">
          {prices?.status === "verified" ? <Pill tone="measured">verificato</Pill> : prices?.status === "failed" ? <Pill tone="loss">fallito</Pill> : <Pill tone="neutral">non verificato</Pill>}
          {prices?.status ? <span className="muted">{[prices.stage && `fase ${prices.stage}`, prices.at && formatMoment(prices.at), prices.error_code].filter(Boolean).join(" · ")}</span> : null}
        </Row>
        {["morningstar", "yahoo", "borsaitaliana", ...(cryptoEnabled ? ["coingecko", "esplora", "evm_rpc", "evm_indexer", "solana_rpc", "cosmos_lcd", "cosmos_registry"] : [])].map((name) => {
          const outcome = outcomes[name];
          return <Row key={name} term={`${PROVIDERS[name]}, ultima chiamata`}>
            {outcome ? <>
              <Pill tone={outcome.status === "ok" ? "measured" : "loss"}>{outcome.status === "ok" ? "ok" : "fallita"}</Pill>
              <span className="muted">{[formatMoment(outcome.at), outcome.operation, outcome.error_code].filter(Boolean).join(" · ")}</span>
            </> : <span className="muted">nessuna dall’avvio</span>}
          </Row>;
        })}
      </dl>
      <p className="note">Questo controllo non apre il browser e non contatta i provider: una sessione presente non garantisce l’accesso a Morningstar. Per provarli usa i Test dei provider.</p>
    </section>
    {cryptoEnabled ? <CryptoProvidersCard /> : null}
  </div>;
}
