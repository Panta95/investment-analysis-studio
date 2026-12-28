import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";

import { getInstrumentTax, reconstructTax, saveInstrumentTax } from "../../api/tax";
import { useConfirm } from "../../components/ConfirmDialog";
import DecimalField from "../../components/DecimalField";
import Icon from "../../components/ui/Icon";
import { Card } from "../../components/ui/Layout";
import { MoreMenu } from "../../components/ui/Menu";
import { Pill } from "../../components/ui/Pill";
import SidePanel, { PanelFormActions } from "../../components/ui/SidePanel";
import { useHistoryDraft } from "../../history/HistoryProvider";
import { errorMessage, formatCurrency, formatDate, formatNumber, formatSignedCurrency } from "../../lib/format";
import { taxNumber } from "../../lib/tax";
import type { PortfolioSummary } from "../../types/portfolio";
import type { TaxAdjustment, TaxProfile, TaxSnapshot, TaxWallet, TaxWalletValues, TaxWorkspace } from "../../types/tax";
import type { AccountSummary } from "../../types/wealth";
import { walletSources } from "./WalletPanels";
import { cents, expiryYear, instrumentTag, readingTotal } from "./model";

/** Che cosa apre la scheda arrivando da un'altra: una lettura nuova o la
 *  rettifica di un'operazione del registro. */
export type WalletRequest = { kind: "reading" } | { kind: "adjust"; transactionId: string };

const values = (wallet: TaxWallet): TaxWalletValues => ({
  name: wallet.name, portfolio_ids: wallet.portfolio_ids, snapshots: wallet.snapshots, profiles: wallet.profiles,
  adjustments: wallet.adjustments, confirmed_zero: wallet.confirmed_zero, snapshot_mode: wallet.snapshot_mode ?? "baseline", account_id: wallet.account_id ?? null,
});

const TYPE_LABELS: Record<string, string> = { buy: "Acquisto", sell: "Vendita", redemption: "Rimborso", dividend: "Provento", transfer_in: "Trasferimento in entrata", split: "Frazionamento" };

/**
 * Le impostazioni dello zainetto in card: lo zainetto col suo conto, le
 * letture dalla banca, i profili fiscali, le rettifiche, l'eliminazione.
 * Nome, conto, uso delle letture e "storico senza minus" sono una bozza con
 * la barra in basso; letture e rettifiche si salvano dal loro pannello.
 */
export default function WalletTab({ workspace, wallets, portfolios, accounts, request, onRequestHandled, onSave, onReload, onActivate, onDelete, onProfileConfirmed, canDelete }: {
  workspace: TaxWorkspace;
  wallets: TaxWallet[];
  portfolios: PortfolioSummary[];
  accounts: AccountSummary[];
  request: WalletRequest | null;
  onRequestHandled: () => void;
  onSave: (values: TaxWalletValues, message: string) => Promise<void>;
  /** Rilegge lo zainetto salvato: la bozza riparte da lì. */
  onReload: () => Promise<void>;
  onActivate: () => void;
  onDelete: () => void;
  onProfileConfirmed: (name: string) => Promise<void>;
  canDelete: boolean;
}) {
  const wallet = workspace.wallet;
  const confirm = useConfirm();
  const [draft, setDraft] = useState<TaxWalletValues>(() => values(wallet));
  const [saved, setSaved] = useState<TaxWalletValues>(() => values(wallet));
  const [panel, setPanel] = useState<{ kind: "reading"; reading?: TaxSnapshot } | { kind: "adjust"; transactionId?: string } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const changed = JSON.stringify(draft) !== JSON.stringify(saved);
  useHistoryDraft(`tax-wallet-${wallet.id}`, changed, async () => {
    setSaved(values(wallet));
  });

  useEffect(() => {
    if (!request) return;
    setPanel(request.kind === "reading" ? { kind: "reading" } : { kind: "adjust", transactionId: request.transactionId });
    onRequestHandled();
  }, [request, onRequestHandled]);

  const sources = walletSources(portfolios, accounts, wallets, wallet.id);
  const source = sources.find((item) => item.portfolioIds.some((id) => draft.portfolio_ids.includes(id)));
  const members = portfolios.filter((item) => draft.portfolio_ids.includes(item.id));
  const patch = (next: Partial<TaxWalletValues>) => { setDraft((old) => ({ ...old, ...next })); setError(""); };

  /** Salva e lascia l'errore a chi chiama: un pannello lo mostra al suo interno. */
  async function persist(next: TaxWalletValues, message: string) {
    setBusy(true);
    try { await onSave(next, message); } finally { setBusy(false); }
  }

  async function save(next: TaxWalletValues, message: string) {
    setBusy(true);
    setError("");
    try {
      await onSave(next, message);
      return true;
    } catch (currentError) {
      setError(errorMessage(currentError));
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function removeReading(reading: TaxSnapshot) {
    if (!await confirm({ title: "Togli la lettura", message: `Togliere la lettura del ${formatDate(reading.as_of)}? Il saldo si ricostruisce dalla lettura precedente o dall'origine. Si annulla dalla Cronologia.`, danger: true })) return;
    await save({ ...draft, snapshots: draft.snapshots.filter((item) => item.as_of !== reading.as_of) }, "Lettura tolta.");
  }

  async function removeAdjustment(id: string) {
    if (!await confirm({ title: "Togli la rettifica", message: "Togliere la rettifica? Il calcolo fiscale torna a quello dell'operazione. Si annulla dalla Cronologia.", danger: true })) return;
    const next = { ...draft.adjustments };
    delete next[id];
    await save({ ...draft, adjustments: next }, "Rettifica tolta.");
  }

  return <div className="tax-settings">
    <Card title="Zainetto">
      <div className="form-grid">
        <label className="field-stack compact-field"><span>Nome</span>
          <input maxLength={160} value={draft.name} onChange={(event) => patch({ name: event.target.value })} aria-label="Nome dello zainetto" /></label>
        <label className="field-stack compact-field"><span>Conto</span>
          <select aria-label="Conto dello zainetto" value={source?.key ?? ""} onChange={(event) => {
            const next = sources.find((item) => item.key === event.target.value);
            if (next) patch({ portfolio_ids: next.portfolioIds });
          }}>
            {!source ? <option value="">Scegli il conto</option> : null}
            {sources.map((item) => <option key={item.key} value={item.key} disabled={Boolean(item.owner)}>{item.label}{item.owner ? ` · ha già lo zainetto «${item.owner}»` : ""}</option>)}
          </select></label>
      </div>
      <div className="tax-members">
        <span className="label">Portafogli compresi</span>
        <div className="tax-chips">{members.length ? members.map((item) => <Link key={item.id} className="tax-chip" to={`/portfolios/real/${item.id}`}>{item.name}</Link>) : <span className="small muted">nessuno</span>}</div>
        <p className="small muted">Uno zainetto per conto, come presso la banca: comprende tutti i portafogli collegati {source?.accountId ? `al ${source.label}` : "al conto"}, anche quelli creati in seguito.</p>
      </div>
      <div className="tax-status-line">
        <Pill tone={wallet.automatic ? "measured" : "neutral"}>{wallet.automatic ? "Addebiti automatici attivi" : "Addebiti non ancora attivi"}</Pill>
        <span className="small">{wallet.automatic
          ? "Le imposte si scrivono sul conto alla data prevista; importazioni e modifiche le ricalcolano."
          : "Le imposte sono calcolate ma non scritte sul conto."}</span>
        {!wallet.automatic ? <button type="button" className="button button-small button-primary" onClick={onActivate}>Attiva</button> : null}
      </div>
    </Card>

    <Card title="Letture dalla banca" aside={<button type="button" className="button button-small" onClick={() => setPanel({ kind: "reading" })}><Icon name="plus" size={13} />Nuova lettura</button>}>
      <div className="tax-mode">
        <span className="label">Come usare le letture</span>
        <div className="segmented" role="group" aria-label="Uso delle letture">
          {([["baseline", "Saldo di riferimento"], ["comparison", "Solo confronto"]] as const).map(([value, label]) =>
            <button key={value} type="button" className={(draft.snapshot_mode ?? "baseline") === value ? "active" : undefined}
              aria-pressed={(draft.snapshot_mode ?? "baseline") === value} onClick={() => patch({ snapshot_mode: value })}>{label}</button>)}
        </div>
        <span className="small muted">{(draft.snapshot_mode ?? "baseline") === "baseline"
          ? "L'ultima lettura è il punto di partenza: l'app ricostruisce solo gli eventi successivi."
          : "L'app ricostruisce tutto dall'origine; le letture servono solo per il confronto."}</span>
      </div>
      {draft.snapshots.length ? <table className="data-table data-table-compact tax-readings">
        <thead><tr><th>Data</th><th className="num">Minus</th><th>Per anno di origine</th><th className="num">Scarto</th><th aria-hidden="true" /></tr></thead>
        <tbody>{[...draft.snapshots].reverse().map((reading) => {
          const comparison = workspace.ledger.comparisons.find((item) => item.date === reading.as_of);
          return <tr key={reading.as_of}>
            <td className="figure">{formatDate(reading.as_of)}{reading.note ? <span className="sub">{reading.note}</span> : null}</td>
            <td className="num figure">{formatCurrency(readingTotal(reading.buckets))}</td>
            <td><div className="tax-chips">{reading.buckets.map((bucket) => <span key={bucket.year ?? "none"} className="tax-year-chip">{bucket.year ?? "anno?"} <b>{formatNumber(Number(bucket.amount), 2)}</b></span>)}</div></td>
            <td className="num">{comparison && !comparison.incomplete ? <span className={Math.abs(comparison.difference) >= 0.005 ? "warn-text figure" : "figure"} title={`Ricostruito dall'origine: ${formatCurrency(comparison.calculated_balance)}`}>{formatSignedCurrency(comparison.difference)}</span> : <span className="muted">—</span>}</td>
            <td className="row-menu-cell"><MoreMenu label={`Azioni · lettura del ${formatDate(reading.as_of)}`} items={[
              { label: "Modifica la lettura", icon: "edit", onSelect: () => setPanel({ kind: "reading", reading }) },
              { label: "Togli la lettura", icon: "x", danger: true, separated: true, disabled: busy, onSelect: () => void removeReading(reading) },
            ]} /></td>
          </tr>;
        })}</tbody>
      </table> : <p className="empty-state">Nessuna lettura: inserisci il prospetto delle minus della banca, diviso per anno di origine.</p>}
      <label className="check-line tax-zero"><input type="checkbox" checked={draft.confirmed_zero} onChange={(event) => patch({ confirmed_zero: event.target.checked })} />
        <span>Lo storico parte senza minus pregresse. <span className="muted">Serve solo se non c'è una lettura all'inizio dello storico.</span></span></label>
      {workspace.ledger.comparisons.some((item) => !item.incomplete) ? <p className="small muted">Lo scarto confronta ogni lettura con la ricostruzione dall'origine alla stessa data.</p> : null}
    </Card>

    <ProfilesCard workspace={workspace} onConfirmed={onProfileConfirmed} />

    <Card title="Rettifiche fiscali delle operazioni" className="tax-wide" aside={<>
      <span>Cambiano solo i calcoli fiscali, non le operazioni</span>
      <button type="button" className="button button-small" onClick={() => setPanel({ kind: "adjust" })}><Icon name="plus" size={13} />Nuova rettifica</button>
    </>}>
      {Object.keys(draft.adjustments).length ? <table className="data-table data-table-compact">
        <thead><tr><th>Operazione</th><th>Cosa cambia</th><th>Nota</th><th aria-hidden="true" /></tr></thead>
        <tbody>{Object.entries(draft.adjustments).map(([id, adjustment]) => {
          const transaction = workspace.transactions.find((item) => item.id === id);
          return <tr key={id}>
            <td>{transaction ? <>{formatDate(transaction.trade_date)} · {TYPE_LABELS[transaction.type] ?? transaction.type} {transaction.card_name}
              <span className="sub">{portfolios.find((item) => item.id === transaction.portfolio_id)?.name ?? ""}{transaction.quantity ? ` · ${formatNumber(transaction.quantity, transaction.quantity % 1 ? 4 : 0)}` : ""}</span></>
              : <span className="muted">Operazione eliminata<span className="sub">conservata: torna valida se ripristini l'operazione</span></span>}</td>
            <td>{adjustmentSummary(adjustment)}</td>
            <td className="small">{adjustment.note || <span className="muted">—</span>}</td>
            <td className="row-menu-cell"><MoreMenu label="Azioni · rettifica" items={[
              ...(transaction ? [{ label: "Modifica la rettifica", icon: "edit" as const, onSelect: () => setPanel({ kind: "adjust", transactionId: id }) }] : []),
              { label: "Togli la rettifica", icon: "x", danger: true, separated: Boolean(transaction), disabled: busy, onSelect: () => void removeAdjustment(id) },
            ]} /></td>
          </tr>;
        })}</tbody>
      </table> : <p className="empty-state">Nessuna rettifica. Servono quando la banca calcola diversamente da come risulta dalle operazioni: costo medio, data fiscale, scarto di emissione.</p>}
    </Card>

    <section className="card danger-zone tax-wide">
      <div>
        <h2>Elimina zainetto</h2>
        <p>Toglie letture, rettifiche e scenari.{wallet.automatic ? " Gli addebiti automatici escono dal conto; i movimenti inseriti a mano" : " I movimenti del conto"} e le operazioni restano. Si annulla dalla Cronologia, tranne gli scenari.</p>
      </div>
      <button type="button" className="button button-danger" disabled={!canDelete || busy} title={canDelete ? undefined : "Serve l'abilitazione alla cancellazione: chiedila all'utente principale."} onClick={onDelete}>Elimina zainetto</button>
    </section>

    {error ? <div className="error-banner tax-wide" role="alert">{error}</div> : null}

    {changed ? <div className="draft-bar" role="region" aria-label="Modifiche non salvate">
      <span>Modifiche allo zainetto non salvate{saved.name !== values(wallet).name || JSON.stringify(saved) !== JSON.stringify(values(wallet)) ? " · i valori salvati sono cambiati nel frattempo" : ""}</span>
      <div className="draft-bar-actions">
        <button type="button" className="button" disabled={busy} onClick={async () => {
          if (!await confirm({ title: "Scarta le modifiche", message: "Scartare le modifiche e rileggere i valori salvati?" })) return;
          setDraft(values(wallet)); setSaved(values(wallet)); setError("");
          await onReload().catch((currentError) => setError(errorMessage(currentError)));
        }}>Scarta</button>
        <button type="button" className="button button-primary" disabled={busy} onClick={() => void save(draft, "Zainetto salvato.")}>Salva zainetto</button>
      </div>
    </div> : null}

    {panel?.kind === "reading" ? <ReadingPanel workspace={workspace} draft={draft} reading={panel.reading} busy={busy} unsaved={changed}
      onClose={() => setPanel(null)}
      onSave={async (snapshots, message) => { await persist({ ...draft, snapshots }, message); setPanel(null); }} /> : null}
    {panel?.kind === "adjust" ? <AdjustmentPanel workspace={workspace} draft={draft} transactionId={panel.transactionId} busy={busy} unsaved={changed} portfolios={portfolios}
      onClose={() => setPanel(null)}
      onSave={async (id, adjustment) => { await persist({ ...draft, adjustments: { ...draft.adjustments, [id]: adjustment } }, "Rettifica salvata: compensazioni e addebiti successivi sono ricalcolati."); setPanel(null); }} /> : null}
  </div>;
}

function adjustmentSummary(adjustment: TaxAdjustment) {
  const parts = [
    adjustment.fiscal_date ? `Data fiscale ${formatDate(adjustment.fiscal_date)}` : null,
    adjustment.sequence ? `ordine ${adjustment.sequence} nella giornata` : null,
    adjustment.fiscal_cost_eur != null ? `Costo fiscale ${formatCurrency(Number(adjustment.fiscal_cost_eur))}` : null,
    adjustment.fiscal_result_eur != null ? `Plus/minus ${formatSignedCurrency(Number(adjustment.fiscal_result_eur))}` : null,
    adjustment.capital_income_eur != null ? `Reddito di capitale ${formatCurrency(Number(adjustment.capital_income_eur))}` : null,
  ].filter(Boolean);
  return parts.length ? parts.join(" · ") : <span className="muted">nessun valore</span>;
}

const KIND_LABELS: Record<TaxProfile["kind"], [string, string]> = {
  diverse: ["Redditi diversi", "compensano le minus"],
  fund: ["Reddito di capitale", "le plus non compensano; le minus sì"],
  unsupported: ["Da classificare", "operazioni escluse dal calcolo"],
};
const INCOME_LABELS: Record<string, string> = { capital: "Redditi di capitale", diverse: "Redditi diversi", unsupported: "Da classificare" };

/** I profili fiscali degli strumenti dello zainetto: valgono per tutti i
 *  portafogli e si modificano nella scheda dello strumento; un profilo
 *  suggerito si conferma dalla riga. */
function ProfilesCard({ workspace, onConfirmed }: { workspace: TaxWorkspace; onConfirmed: (name: string) => Promise<void> }) {
  const suggested = new Set(workspace.suggested_profiles ?? []);
  const types = new Map(workspace.positions.map((item) => [item.card_id, item.instrument_type]));
  // Le posizioni hanno il profilo risolto alla data; le operazioni di
  // strumenti non più posseduti possono non averlo.
  const instruments = [...new Map([...workspace.transactions, ...workspace.positions].map((item) => [item.card_id, { name: item.card_name, profile: item.profile as TaxProfile | null }])).entries()]
    .sort(([a, x], [b, y]) => Number(suggested.has(b)) - Number(suggested.has(a)) || x.name.localeCompare(y.name));
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");

  async function confirmProfile(id: string, name: string) {
    setBusy(id);
    setError("");
    try {
      const profile = await getInstrumentTax(id);
      await saveInstrumentTax(id, profile);
      await onConfirmed(name);
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setBusy(null);
    }
  }

  return <Card title="Profili fiscali degli strumenti" className="tax-wide" aside={<span>Valgono per tutti i tuoi portafogli; si modificano nella scheda dello strumento</span>}>
    {error ? <div className="error-banner" role="alert">{error}</div> : null}
    {instruments.length ? <div className="table-wrap"><table className="data-table data-table-compact tax-profiles">
      <thead><tr><th>Strumento</th><th>Plus</th><th>Proventi</th><th className="num">Aliquota</th><th>Stato</th><th aria-hidden="true" /></tr></thead>
      <tbody>{instruments.map(([id, item]) => {
        const profile = item.profile as (TaxProfile & { income_kind?: string }) | null;
        const [kind, note] = (profile && KIND_LABELS[profile.kind]) || ["Profilo nella scheda", "strumento non più posseduto"];
        const share = Number(profile?.government_share ?? 0);
        return <tr key={id}>
          <td>{types.get(id) ? <span className="type-tag">{instrumentTag(types.get(id))}</span> : null}<span className="row-name">{item.name}</span></td>
          <td>{kind}<span className="sub">{note}</span></td>
          <td>{profile ? INCOME_LABELS[profile.income_kind ?? "capital"] ?? "—" : "—"}</td>
          <td className="num figure">{profile ? `${formatNumber(Number(profile.rate), Number(profile.rate) % 1 ? 1 : 0)} %` : "—"}{share > 0 ? <span className="sub">{formatNumber(share, 0)} % titoli di Stato</span> : null}</td>
          <td>{suggested.has(id) ? <Pill tone="estimate">Suggerito: da confermare</Pill> : <Pill tone="measured">Confermato</Pill>}</td>
          <td className="tax-row-actions">
            {suggested.has(id) ? <button type="button" className="button button-small button-primary" disabled={busy === id} onClick={() => void confirmProfile(id, item.name)} aria-label={`Conferma il profilo di ${item.name}`}>Conferma</button> : null}
            <Link className={suggested.has(id) ? "button button-small" : "link-action"} to={`/instruments/${id}?view=tax`}>{suggested.has(id) ? "Correggi nella scheda" : "Scheda"}</Link>
          </td>
        </tr>;
      })}</tbody>
    </table></div> : <p className="empty-state">Nessuno strumento: i profili compaiono con le operazioni dei portafogli dello zainetto.</p>}
  </Card>;
}

type BucketDraft = { year: string; amount: string };

/** Nuova lettura (o modifica): il saldo della banca per anno di origine, con
 *  il totale e lo scarto dal ricostruito prima di salvare. */
function ReadingPanel({ workspace, draft, reading, busy, unsaved, onClose, onSave }: {
  workspace: TaxWorkspace;
  draft: TaxWalletValues;
  reading?: TaxSnapshot;
  busy: boolean;
  unsaved: boolean;
  onClose: () => void;
  onSave: (snapshots: TaxSnapshot[], message: string) => Promise<void>;
}) {
  const confirm = useConfirm();
  const [day, setDay] = useState(reading?.as_of ?? workspace.state.as_of);
  const [note, setNote] = useState(reading?.note ?? "");
  const [buckets, setBuckets] = useState<BucketDraft[]>(() => reading?.buckets.map((bucket) => ({ year: bucket.year == null ? "" : String(bucket.year), amount: String(bucket.amount).replace(".", ",") })) ?? [{ year: "", amount: "" }]);
  const [rebuilt, setRebuilt] = useState<{ day: string; balance: number; buckets: { year: number | null; amount: string | number }[] } | null>(null);
  const [rebuildError, setRebuildError] = useState("");
  const [error, setError] = useState("");

  // Il ricostruito dall'app alla data della lettura, per lo scarto.
  useEffect(() => {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return;
    let live = true;
    setRebuildError("");
    const timer = window.setTimeout(() => {
      reconstructTax(workspace.wallet.id, day, draft.confirmed_zero)
        .then((state) => { if (live) setRebuilt({ day, balance: state.balance, buckets: state.buckets }); })
        .catch((currentError) => { if (live) { setRebuilt(null); setRebuildError(errorMessage(currentError)); } });
    }, 250);
    return () => { live = false; window.clearTimeout(timer); };
  }, [workspace.wallet.id, day, draft.confirmed_zero]);

  const parsed = buckets.map((bucket) => { try { return taxNumber(bucket.amount, "Minus") ?? 0; } catch { return 0; } });
  const total = cents(parsed.reduce((sum, value) => sum + value, 0));

  async function submit(event: FormEvent) {
    event.preventDefault();
    try {
      if (!day) throw new Error("Indica la data della lettura.");
      if (buckets.some((bucket) => !bucket.year.trim())) throw new Error("Indica l'anno di origine di ogni importo: senza, la minus non scadrebbe mai e il saldo risulterebbe più alto del vero.");
      const rows = buckets.map((bucket) => ({ year: Number(bucket.year), amount: taxNumber(bucket.amount, "Minus")! }));
      if (rows.some((row) => row.amount < 0 || !Number.isInteger(row.year) || row.year < 1900 || row.year > Number(day.slice(0, 4)))) throw new Error("Importi non negativi e anni non successivi alla lettura.");
      if (new Set(rows.map((row) => row.year)).size !== rows.length) throw new Error("Inserisci un solo importo per ogni anno.");
      const replaced = draft.snapshots.some((item) => item.as_of === day && item.as_of !== reading?.as_of);
      if (replaced && !await confirm({ title: "Sostituisci la lettura", message: `C'è già una lettura del ${formatDate(day)}: sostituirla?` })) return;
      const snapshots = [...draft.snapshots.filter((item) => item.as_of !== day && item.as_of !== reading?.as_of), { as_of: day, note, buckets: rows }]
        .sort((a, b) => a.as_of.localeCompare(b.as_of));
      setError("");
      await onSave(snapshots, reading ? "Lettura aggiornata." : "Lettura salvata: è il nuovo riferimento per gli eventi successivi.");
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }

  return <SidePanel title={reading ? `Lettura del ${formatDate(reading.as_of)}` : "Nuova lettura dalla banca"} onClose={onClose} focusField>
    <form className="panel-form" onSubmit={(event) => void submit(event)}>
      <p className="small muted">Copia dal prospetto delle minus della banca il saldo residuo a fine giornata, già equivalente al 26 %, diviso per anno di origine. L'anno serve a calcolare la scadenza.</p>
      <div className="form-grid">
        <label className="field-stack compact-field"><span>Data della lettura</span><input type="date" value={day} onChange={(event) => setDay(event.target.value)} /></label>
        <label className="field-stack compact-field"><span>Nota</span><input maxLength={1000} placeholder="Es. prospetto di novembre" value={note} onChange={(event) => setNote(event.target.value)} /></label>
      </div>
      <div className="tax-bucket-rows">
        {buckets.map((bucket, index) => <div key={index} className="tax-bucket-row">
          <label className="field-stack compact-field"><span>Anno di origine</span>
            <input inputMode="numeric" placeholder="Es. 2023" aria-label="Anno di origine" value={bucket.year} onChange={(event) => setBuckets((old) => old.map((item, i) => i === index ? { ...item, year: event.target.value } : item))} />
            <small>{/^\d{4}$/.test(bucket.year) ? `scade il 31/12/${expiryYear(Number(bucket.year))}` : "dal prospetto della banca"}</small></label>
          <DecimalField label="Minus (€)" name={`reading-${index}`} value={bucket.amount} onChange={(amount) => setBuckets((old) => old.map((item, i) => i === index ? { ...item, amount } : item))} hint=" " />
          <button type="button" className="icon-button" aria-label={`Togli l'anno ${bucket.year || index + 1}`} disabled={buckets.length === 1}
            onClick={() => setBuckets((old) => old.filter((_, i) => i !== index))}><Icon name="close" size={14} /></button>
        </div>)}
      </div>
      <div className="panel-form-actions">
        <button type="button" className="button button-small" onClick={() => setBuckets((old) => [...old, { year: "", amount: "" }])}><Icon name="plus" size={12} />Aggiungi un anno</button>
        <button type="button" className="button button-small button-quiet" disabled={!rebuilt || rebuilt.day !== day}
          onClick={() => { if (rebuilt) { setBuckets(rebuilt.buckets.map((bucket) => ({ year: bucket.year == null ? "" : String(bucket.year), amount: String(bucket.amount).replace(".", ",") }))); if (!note) setNote("Ricostruzione dell'app, da verificare con la banca"); } }}>
          Precompila con la ricostruzione dell'app</button>
      </div>
      <dl className="recap">
        <div><dt>Totale della lettura</dt><dd className="figure">{formatCurrency(total)}</dd></div>
        <div><dt>Ricostruito dall'app alla stessa data</dt><dd className="figure">{rebuilt && rebuilt.day === day ? formatCurrency(rebuilt.balance) : "—"}</dd></div>
        <div><dt>Differenza</dt><dd className="figure">{rebuilt && rebuilt.day === day ? formatSignedCurrency(cents(total - rebuilt.balance)) : "—"}</dd></div>
      </dl>
      {rebuildError ? <p className="small muted">Ricostruzione non disponibile: {rebuildError}</p> : null}
      {unsaved ? <p className="small warn-text">Salvando la lettura salvi anche le altre modifiche dello zainetto ancora in bozza.</p> : null}
      {error ? <div className="error-banner" role="alert">{error}</div> : null}
      <PanelFormActions submit="Salva la lettura" disabled={busy} onCancel={onClose} />
    </form>
  </SidePanel>;
}

/** La rettifica fiscale di un'operazione: cambia solo il calcolo fiscale, non
 *  l'operazione. Compensazioni e addebiti successivi si ricalcolano. */
function AdjustmentPanel({ workspace, draft, transactionId, busy, unsaved, portfolios, onClose, onSave }: {
  workspace: TaxWorkspace;
  draft: TaxWalletValues;
  transactionId?: string;
  busy: boolean;
  unsaved: boolean;
  portfolios: PortfolioSummary[];
  onClose: () => void;
  onSave: (id: string, adjustment: TaxAdjustment) => Promise<void>;
}) {
  const [id, setId] = useState(transactionId ?? "");
  const initial = (key: string) => {
    const value = draft.adjustments[key];
    const text = (field: unknown) => field == null ? "" : String(field).replace(".", ",");
    return { fiscal_date: value?.fiscal_date ?? "", sequence: String(value?.sequence ?? 0), cost: text(value?.fiscal_cost_eur), result: text(value?.fiscal_result_eur), capital: text(value?.capital_income_eur), note: value?.note ?? "" };
  };
  const [form, setForm] = useState(() => initial(transactionId ?? ""));
  const [error, setError] = useState("");
  const transaction = workspace.transactions.find((item) => item.id === id);
  const set = (next: Partial<typeof form>) => setForm((old) => ({ ...old, ...next }));

  async function submit(event: FormEvent) {
    event.preventDefault();
    try {
      if (!id) throw new Error("Scegli l'operazione da rettificare.");
      const sequence = Number(form.sequence || 0);
      if (!Number.isInteger(sequence) || sequence < 0) throw new Error("L'ordine nella giornata è un numero intero, da 0.");
      const adjustment: TaxAdjustment = {
        fiscal_date: form.fiscal_date || null,
        sequence,
        fiscal_cost_eur: taxNumber(form.cost, "Costo fiscale", true),
        fiscal_result_eur: taxNumber(form.result, "Plus/minus rettificata", true),
        capital_income_eur: taxNumber(form.capital, "Reddito di capitale", true),
        note: form.note,
      };
      setError("");
      await onSave(id, adjustment);
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }

  const options = [...workspace.transactions].sort((a, b) => b.trade_date.localeCompare(a.trade_date));
  return <SidePanel title="Rettifica fiscale di un'operazione" onClose={onClose} focusField wide>
    <form className="panel-form" onSubmit={(event) => void submit(event)}>
      <label className="field-stack compact-field"><span>Operazione</span>
        <select value={id} onChange={(event) => { setId(event.target.value); setForm(initial(event.target.value)); }}>
          <option value="">Scegli un'operazione</option>
          {options.map((item) => <option key={item.id} value={item.id}>{formatDate(item.trade_date)} · {TYPE_LABELS[item.type] ?? item.type} {item.card_name}{item.quantity ? ` · ${formatNumber(item.quantity, item.quantity % 1 ? 4 : 0)}` : ""}{draft.adjustments[item.id] ? " · già rettificata" : ""}</option>)}
        </select></label>
      {transaction ? <p className="small muted">{portfolios.find((item) => item.id === transaction.portfolio_id)?.name} · data fiscale calcolata {formatDate(transaction.fiscal_date)} ({transaction.date_source})</p> : null}
      <fieldset className="form-grid tax-plain-fieldset" disabled={!id}>
        <label className="field-stack compact-field"><span>Data fiscale</span><input type="date" value={form.fiscal_date} onChange={(event) => set({ fiscal_date: event.target.value })} /><small>vuota: quella calcolata</small></label>
        <label className="field-stack compact-field"><span>Ordine nella giornata</span><input inputMode="numeric" value={form.sequence} onChange={(event) => set({ sequence: event.target.value })} /><small>a parità di data, prima i numeri bassi</small></label>
        <DecimalField label="Costo fiscale totale (€)" name="adjust-cost" value={form.cost} onChange={(cost) => set({ cost })}
          hint="Acquisto: capitale senza commissioni. Vendita: costo della quantità venduta con gli oneri d'acquisto (per un fondo, senza: restano una minus a parte)." />
        <DecimalField label="Plus/minus rettificata (€)" name="adjust-result" value={form.result} onChange={(result) => set({ result })}
          hint="Come nella contabile, senza il reddito di capitale; per un fondo, solo la differenza di prezzo." />
        <div className="tax-wide"><DecimalField label="Reddito di capitale (€)" name="adjust-capital" value={form.capital} onChange={(capital) => set({ capital })}
          hint="Per esempio lo scarto di emissione: tassato a parte, non tocca le minus. Vuoto, per un'obbligazione importata vale lo scarto maturato; zero lo esclude." /></div>
        <label className="field-stack compact-field tax-wide"><span>Nota</span><input maxLength={1000} value={form.note} onChange={(event) => set({ note: event.target.value })} /></label>
      </fieldset>
      <p className="small muted">Cambia solo il calcolo fiscale: l'operazione resta com'è. Compensazioni e addebiti successivi si ricalcolano.</p>
      {unsaved ? <p className="small warn-text">Salvando la rettifica salvi anche le altre modifiche dello zainetto ancora in bozza.</p> : null}
      {error ? <div className="error-banner" role="alert">{error}</div> : null}
      <PanelFormActions submit="Salva la rettifica" disabled={busy || !id} onCancel={onClose} />
    </form>
  </SidePanel>;
}

