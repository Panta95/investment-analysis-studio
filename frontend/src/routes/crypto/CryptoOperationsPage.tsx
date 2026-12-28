import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import {
  cryptoExportUrl, deleteCryptoOperation, getCryptoOperationOptions, getCryptoReconcile, listCryptoOperations, type OperationFilters
} from "../../api/crypto";
import { useConfirm } from "../../components/ConfirmDialog";
import PageSkeleton from "../../components/PageSkeleton";
import SegmentedControl from "../../components/SegmentedControl";
import Icon from "../../components/ui/Icon";
import { Card, MeasureStrip, PageHead } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import SidePanel from "../../components/ui/SidePanel";
import Switch from "../../components/ui/Switch";
import WarnStrip from "../../components/ui/WarnStrip";
import { useAuth } from "../../auth/AuthContext";
import { GuideHelp } from "../../guide/GuideHelp";
import { MISSING, NOT_APPLICABLE, errorMessage, formatCurrency, formatDate } from "../../lib/format";
import type { CryptoOperation, OperationKind, OperationList, OperationOptions, Reconcile } from "../../types/crypto";
import { AssetBadge, NETWORK_LABELS } from "./common";
import OperationForm, { seedFromOperation, type OperationSeed } from "./OperationForm";
import {
  KIND_INFO, ROLE_LABELS, SUBTYPE_LABELS, VALUE_SOURCE_LABELS, dayAndTime, monthLabel, romeMonth, romeYear, signedQuantity, sourceLabel, whereOf
} from "./operations";

const PAGE = 50;

export default function CryptoOperationsPage() {
  const navigate = useNavigate();
  const { canDelete } = useAuth();
  const confirm = useConfirm();
  const [list, setList] = useState<OperationList | null>(null);
  const [options, setOptions] = useState<OperationOptions | null>(null);
  const [reconcile, setReconcile] = useState<Reconcile | null>(null);
  // Dal Fisco si arriva con l'operazione cercata e aperta, o con un asset.
  const [params] = useSearchParams();
  const [filters, setFilters] = useState<OperationFilters>(() => (params.get("asset") ? { asset_id: params.get("asset")! } : {}));
  const [query, setQuery] = useState(() => params.get("q") ?? "");
  const [limit, setLimit] = useState(PAGE);
  const [open, setOpen] = useState<string | null>(() => params.get("open"));
  const [form, setForm] = useState<{ seed: OperationSeed | null } | null>(null);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const sequence = useRef(0);

  const load = useCallback(async () => {
    const ticket = ++sequence.current;
    try {
      const [payload, extra, checks] = await Promise.all([
        listCryptoOperations({ ...filters, q: query.trim() || undefined, limit }),
        getCryptoOperationOptions(),
        getCryptoReconcile().catch(() => null),
      ]);
      if (ticket !== sequence.current) return;
      setList(payload);
      setOptions(extra);
      setReconcile(checks);
      setError("");
    } catch (currentError) {
      if (ticket === sequence.current) setError(errorMessage(currentError));
    }
  }, [filters, query, limit]);
  useEffect(() => {
    const timer = window.setTimeout(() => void load(), query ? 250 : 0);
    return () => window.clearTimeout(timer);
  }, [load, query]);

  const setFilter = (key: keyof OperationFilters, value: string | boolean) => {
    setLimit(PAGE);
    setFilters((current) => ({ ...current, [key]: value || undefined }));
  };

  async function remove(operation: CryptoOperation) {
    const year = romeYear(operation.at);
    const closed = options?.closed_years.find((item) => item.year === year);
    const ok = await confirm({
      title: "Togliere l'operazione?",
      message: `${operation.kind_label} del ${dayAndTime(operation.at).day}. ${operation.imported
        ? "È importata: un nuovo import dello stesso file la riproporrebbe come nuova."
        : "Si toglie dal registro e dai saldi attesi."}${closed
        ? ` Il ${year} è ${closed.origin === "app" ? "chiuso" : "dichiarato"}: i suoi numeri dichiarati non cambiano, cambiano gli strati di oggi e il ricalcolo.`
        : ""}`,
      confirmLabel: "Togli",
      danger: true,
    });
    if (!ok) return;
    try {
      await deleteCryptoOperation(operation.id);
      setMessage(`${operation.kind_label} del ${dayAndTime(operation.at).day} tolto dal registro.`);
      setOpen(null);
      await load();
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }

  if (!list || !options) {
    return <main className="workspace-page">{error ? <div className="error-banner">{error}</div> : <PageSkeleton tiles={4} rows={8} />}</main>;
  }

  const summary = list.summary;
  const empty = summary.count === 0;
  const sources = Object.entries(summary.by_source).sort((a, b) => b[1] - a[1]);

  return <main className="workspace-page crypto-page crypto-operations">
    <section className="page-section">
      <div className="page-band full-bleed">
        <PageHead eyebrow="Cripto" title="Operazioni"
          help={<GuideHelp topic="cripto" />}
          actions={<>
            {!empty ? <button type="button" className="button button-quiet" onClick={() => setExporting(true)}><Icon name="download" />Esporta</button> : null}
            <button type="button" className="button" onClick={() => navigate("/crypto/operations/import")}><Icon name="upload" />Importa</button>
            <button type="button" className="button button-primary" onClick={() => setForm({ seed: null })}><Icon name="plus" />Nuova operazione</button>
          </>} />
      </div>
      {error ? <div className="error-banner">{error}</div> : null}
      {message ? <div className="status-banner" role="status">{message}</div> : null}

      {empty ? <Card>
        <div className="empty-registry">
          <span className="file-ico"><Icon name="file" size={20} /></span>
          <h2>Il registro è vuoto</h2>
          <p>Il valore e i saldi funzionano già senza registro. Il registro serve a sapere <b>come</b> ci sei arrivato: confronta i saldi letti con quelli attesi e prepara il costo di carico e il fisco. Se hai già una storia in un file nel formato di scambio, importala; altrimenti comincia da oggi.</p>
          <div className="empty-actions">
            <button type="button" className="button button-primary" onClick={() => navigate("/crypto/operations/import")}><Icon name="upload" />Importa un registro</button>
            <button type="button" className="button" onClick={() => setForm({ seed: null })}><Icon name="plus" />Registra la prima operazione</button>
          </div>
          <p className="muted small">Chi comincia senza storia può registrare le quantità di oggi come <b>saldo iniziale</b> (tipo «apertura»), con il costo che conosce.</p>
        </div>
      </Card> : <>
        <WarnStrip
          items={summary.attention ? [<><b>{summary.attention === 1 ? "1 operazione da controllare." : `${summary.attention} operazioni da controllare.`}</b> Proventi senza controvalore o trattamenti ancora da decidere.</>] : []}
          action={!filters.attention ? <button type="button" className="link-action" onClick={() => setFilter("attention", true)}>Mostrale</button> : undefined} />

        <MeasureStrip items={[
          { label: "Operazioni", value: summary.count.toLocaleString("it-IT"), detail: summary.first_at ? `dal ${dayAndTime(summary.first_at).day} · ultima il ${dayAndTime(summary.last_at!).day}` : null },
          {
            label: "Da dove vengono",
            value: <span className="op-sources">{sources.map(([source, count], index) => <span key={source}>{index ? " · " : ""}<b>{count}</b>{` ${sourceLabel(source)}`}</span>)}</span>,
            detail: <span className="mini-split" aria-hidden="true">{sources.map(([source, count], index) => <span key={source} style={{ width: `${(count / summary.count) * 100}%`, background: ["var(--seq-5)", "var(--seq-3)", "var(--seq-1)", "var(--chart-cash)"][index % 4] }} />)}</span>
          },
          {
            label: "Rettifiche", value: summary.adjustments,
            detail: <>ognuna con il suo motivo{summary.adjustments ? <> · <button type="button" className="link-action" onClick={() => setFilter("kind", "adjustment")}>vedile</button></> : null}</>
          },
          {
            label: "Registro e saldi letti",
            value: reconcile && reconcile.summary.compared ? <>{reconcile.summary.ok} <span className="muted op-of">su {reconcile.summary.compared} tornano</span></> : NOT_APPLICABLE,
            detail: reconcile && reconcile.summary.compared
              ? <>{reconcile.summary.explained ? `${reconcile.summary.explained} spiegate · ` : ""}{reconcile.summary.mismatch
                ? <Link to="/crypto/checks#letto-atteso">{reconcile.summary.mismatch} da spiegare</Link> : "nessuna da spiegare"} in Verifiche</>
              : "nessun saldo letto da confrontare"
          },
        ]} />

        <Card className="op-registry">
          <div className="op-toolbar">
            <label className="search-op"><span className="sr-only">Cerca</span><Icon name="search" size={14} />
              <input value={query} placeholder="Cerca per asset, venue, nota o riferimento (Swap#113, riga 2231…)" onChange={(event) => { setQuery(event.target.value); setLimit(PAGE); }} />
            </label>
            <select aria-label="Tipo" value={filters.kind ?? ""} onChange={(event) => setFilter("kind", event.target.value)}>
              <option value="">Tutti i tipi</option>
              {(Object.keys(KIND_INFO) as OperationKind[]).map((kind) => <option key={kind} value={kind}>{KIND_INFO[kind].label}</option>)}
            </select>
            <select aria-label="Asset" value={filters.asset_id ?? ""} onChange={(event) => setFilter("asset_id", event.target.value)}>
              <option value="">Tutti gli asset</option>
              {summary.assets.map((asset) => <option key={asset.id} value={asset.id}>{asset.symbol}</option>)}
            </select>
            <select aria-label="Venue" value={filters.venue_id ?? ""} onChange={(event) => setFilter("venue_id", event.target.value)}>
              <option value="">Tutte le venue</option>
              {summary.venues.map((venue) => <option key={venue.id} value={venue.id}>{venue.name}{venue.archived ? " (archiviata)" : ""}</option>)}
            </select>
            <select aria-label="Anno" value={filters.year ?? ""} onChange={(event) => setFilter("year", event.target.value)}>
              <option value="">Tutti gli anni</option>
              {summary.years.map((year) => <option key={year} value={year}>{year}</option>)}
            </select>
            <select aria-label="Origine" value={filters.source ?? ""} onChange={(event) => setFilter("source", event.target.value)}>
              <option value="">Ogni origine</option>
              {sources.map(([source]) => <option key={source} value={source}>{sourceLabel(source)}</option>)}
            </select>
            <span className="op-toolbar-end">
              <SegmentedControl small ariaLabel="Quali" value={filters.attention ? "1" : "0"} onChange={(value) => setFilter("attention", value === "1")}
                options={[{ value: "0", label: "Tutte" }, { value: "1", label: `Da controllare · ${summary.attention}` }]} />
            </span>
          </div>
          <div className="table-wrap">
            <table className="data-table op-table">
              <thead><tr><th className="caret-cell" aria-hidden="true" /><th>Data</th><th>Tipo</th><th>Movimento</th><th>Dove</th><th className="num">Controvalore</th><th>Trattamento</th><th>Origine</th></tr></thead>
              <tbody>
                {list.results.length ? <OperationRows list={list} open={open} onToggle={(id) => setOpen((current) => current === id ? null : id)}
                  onEdit={(operation) => setForm({ seed: seedFromOperation(operation) })}
                  onDuplicate={(operation) => setForm({ seed: seedFromOperation(operation, true) })}
                  onDelete={canDelete ? (operation) => void remove(operation) : null} /> : <tr><td colSpan={8} className="muted">Nessuna operazione con questi filtri.</td></tr>}
              </tbody>
            </table>
          </div>
          <div className="op-foot">
            <span className="muted small">{filters.attention ? `${list.total} da controllare` : `${list.total.toLocaleString("it-IT")} operazioni${list.total !== summary.count ? ` su ${summary.count.toLocaleString("it-IT")}` : ""}`} · dalla più recente · le date sono in ora italiana</span>
            {list.results.length < list.total ? <button type="button" className="button button-quiet" onClick={() => setLimit((current) => current + PAGE)}>Mostra altre {Math.min(PAGE, list.total - list.results.length)}</button> : null}
          </div>
        </Card>
      </>}
    </section>

    {form ? <OperationForm options={options} seed={form.seed} onClose={() => setForm(null)}
      onSaved={(operation, again) => {
        setMessage(`${operation.kind_label} del ${dayAndTime(operation.at).day} ${form.seed?.id ? "salvato" : "registrato"}.`);
        if (!again) setForm(null);
        setOpen(operation.id);
        void load();
      }} /> : null}
    {exporting ? <ExportPanel years={summary.years} count={summary.count} venues={summary.venues.length} assets={summary.assets.length} onClose={() => setExporting(false)} /> : null}
  </main>;
}

function OperationRows({ list, open, onToggle, onEdit, onDuplicate, onDelete }: {
  list: OperationList;
  open: string | null;
  onToggle: (id: string) => void;
  onEdit: (operation: CryptoOperation) => void;
  onDuplicate: (operation: CryptoOperation) => void;
  onDelete: ((operation: CryptoOperation) => void) | null;
}) {
  let lastMonth = "";
  return <>{list.results.map((operation) => {
    const month = romeMonth(operation.at);
    const header = month !== lastMonth;
    lastMonth = month;
    const when = dayAndTime(operation.at);
    const where = whereOf(operation);
    const isOpen = open === operation.id;
    return <Fragment key={operation.id}>
      {header ? <tr className="op-month"><td colSpan={8}>{monthLabel(month)} · {list.month_counts[month] ?? 0} operazioni</td></tr> : null}
      <tr className={`op-row${isOpen ? " is-open" : ""}${operation.attention.length ? " attn" : ""}`} onClick={() => onToggle(operation.id)}>
        <td className="caret-cell"><button type="button" className="caret-button" aria-expanded={isOpen} aria-label={isOpen ? "Chiudi il dettaglio" : "Apri il dettaglio"}
          onClick={(event) => { event.stopPropagation(); onToggle(operation.id); }}><Icon name={isOpen ? "chev" : "right"} size={14} /></button></td>
        <td><span className="figure">{when.day}</span><span className="sub">{when.time}</span></td>
        <td><span className="op-type"><i style={{ background: KIND_INFO[operation.kind].color }} />{operation.kind_label}</span>
          {operation.subtype ? <span className="sub">{SUBTYPE_LABELS[operation.subtype] ?? operation.subtype}</span> : null}</td>
        <td><Movement operation={operation} /></td>
        <td>{where.from ? <><span className="where-to">{where.from} →</span><span className="where-to">{where.to}</span></> : where.single}
          {where.network ? <span className="sub">{where.network.split(", ").map((item) => NETWORK_LABELS[item] ?? item).join(", ")}</span> : null}</td>
        <td className="num">{operation.eur_value == null
          ? (operation.attention.length ? <span className="status-warn">{MISSING}</span> : NOT_APPLICABLE)
          : formatCurrency(operation.eur_value)}
          {operation.eur_value != null && operation.eur_value_source ? <span className="sub">{VALUE_SOURCE_LABELS[operation.eur_value_source]}</span> : null}</td>
        <td><div className="tr-cell">{operation.treatment.map((pill) => <Pill key={pill.label} tone={pill.tone === "info" ? "info" : pill.tone}>{pill.label}</Pill>)}</div></td>
        <td><span className="ref"><b>{sourceLabel(operation.source)}</b>{operation.source_ref ? <><br />{operation.source_ref}</> : null}</span></td>
      </tr>
      {isOpen ? <tr className="op-detail-row"><td colSpan={8}><OperationDetail operation={operation} onEdit={onEdit} onDuplicate={onDuplicate} onDelete={onDelete} /></td></tr> : null}
    </Fragment>;
  })}</>;
}

function Movement({ operation }: { operation: CryptoOperation }) {
  if (operation.kind === "adjustment" && operation.subtype === "cost") {
    return <div className="legs">{operation.legs.map((leg, index) => {
      const cost = Number(leg.cost_eur ?? 0);
      return <span key={index} className={`leg leg-${cost >= 0 ? "in" : "out"}`}>
        <AssetBadge asset={leg.asset} size={18} />costo {cost >= 0 ? "+" : "−"}{formatCurrency(Math.abs(cost))} {leg.asset.symbol}
      </span>;
    })}</div>;
  }
  const outs = operation.legs.filter((leg) => leg.role === "out");
  const ins = operation.legs.filter((leg) => leg.role === "in");
  const fees = operation.legs.filter((leg) => leg.role === "fee");
  const leg = (item: CryptoOperation["legs"][number], index: number) => <span key={index} className={`leg leg-${item.role}`}>
    <AssetBadge asset={item.asset} size={18} />{signedQuantity(item.quantity, item.asset.symbol)}
  </span>;
  return <>
    <div className="legs">
      {outs.length > 2 ? <span className="leg leg-out">{outs.length} asset</span> : outs.map(leg)}
      {outs.length && ins.length ? <span className="arrow">→</span> : null}
      {ins.length > 2 ? <span className="leg leg-in">{ins.length} asset</span> : ins.map(leg)}
      {!outs.length && !ins.length ? fees.map(leg) : null}
    </div>
    {outs.length > 2 ? <span className="sub">{outs.map((item) => signedQuantity(item.quantity, item.asset.symbol)).join(" · ")}</span> : null}
    {fees.length && (outs.length || ins.length) ? <span className="sub">commissione {fees.map((item) => signedQuantity(item.quantity.replace("-", ""), item.asset.symbol)).join(" · ")}</span> : null}
  </>;
}

function OperationDetail({ operation, onEdit, onDuplicate, onDelete }: {
  operation: CryptoOperation;
  onEdit: (operation: CryptoOperation) => void;
  onDuplicate: (operation: CryptoOperation) => void;
  onDelete: ((operation: CryptoOperation) => void) | null;
}) {
  const rome = dayAndTime(operation.at);
  const utc = dayAndTime(operation.at, "UTC");
  const relevance = operation.relevance_effective;
  return <div className="op-detail">
    <table className="data-table compact-table">
      <thead><tr><th>Venue</th><th>Rete</th><th>Asset</th><th className="num">Quantità</th><th>Ruolo</th>{operation.legs.some((leg) => leg.cost_eur) ? <th className="num">Costo</th> : null}</tr></thead>
      <tbody>{operation.legs.map((leg, index) => <tr key={index}>
        <td>{leg.venue_name}</td>
        <td>{leg.network ? NETWORK_LABELS[leg.network] ?? leg.network : NOT_APPLICABLE}</td>
        <td><span className="leg"><AssetBadge asset={leg.asset} size={18} />{leg.asset.symbol}</span></td>
        <td className={`num figure${leg.role === "in" ? " gain" : ""}`} title={leg.quantity}>{signedQuantity(leg.quantity, leg.asset.symbol)}</td>
        <td className="small muted">{ROLE_LABELS[leg.role]}</td>
        {operation.legs.some((item) => item.cost_eur) ? <td className="num">{leg.cost_eur ? formatCurrency(Number(leg.cost_eur)) : NOT_APPLICABLE}</td> : null}
      </tr>)}</tbody>
    </table>
    <dl className="op-kv">
      <div><dt>Istante</dt><dd className="figure">{rome.day} {rome.time}</dd><dd className="small muted">ora italiana · {utc.day.slice(0, 5)} {utc.time} UTC</dd></div>
      <div><dt>Controvalore</dt><dd className="figure">{operation.eur_value == null ? (operation.attention.length ? MISSING : NOT_APPLICABLE) : formatCurrency(operation.eur_value)}</dd>
        <dd className="small muted">{operation.eur_value == null && operation.kind === "transfer" ? "un trasferimento non ha controvalore"
          : operation.eur_value == null && !operation.valuation ? "non indicato nell'origine"
          : operation.eur_value_source ? VALUE_SOURCE_LABELS[operation.eur_value_source] : operation.valuation ? `da valutare: ${VALUE_SOURCE_LABELS[operation.valuation]}` : ""}</dd></div>
      <div><dt>Rilevanza fiscale</dt>{relevance
        ? <><dd><b>{relevance.forced ? (relevance.relevant ? "rilevante, forzata" : "non rilevante, forzata") : `auto: ${relevance.relevant ? "rilevante" : "non rilevante"}`}</b></dd><dd className="small muted">{relevance.forced ? `nota: ${relevance.why}` : relevance.why}</dd></>
        : <><dd><b>{NOT_APPLICABLE}</b></dd><dd className="small muted">non si applica</dd></>}</div>
      <div><dt>Origine</dt><dd><b>{operation.source === "manual" && !operation.source_ref ? `a mano, il ${formatDate(operation.created_at.slice(0, 10))}` : sourceLabel(operation.source)}</b>
        {operation.source_ref ? <span className="mono"> · {operation.source_ref}</span> : null}</dd>
        {operation.confirmed_by.length ? <dd className="small muted">confermata da {operation.confirmed_by.join(", ")}</dd> : null}
        {operation.source_local_time ? <dd className="small muted">ora nel file: {operation.source_local_time.replace("T", " ")}</dd> : null}</div>
    </dl>
    {operation.reason ? <p className="note-box"><Icon name="edit" size={16} /><span><b>Motivo:</b> {operation.reason}</span></p> : null}
    {operation.note ? <p className="note-box"><Icon name="edit" size={16} /><span><b>Nota:</b> {operation.note}</span></p> : null}
    {operation.attention.map((item) => <p key={item} className="note-box warn"><Icon name="warn" size={16} /><span>{item}</span></p>)}
    <div className="op-actions">
      <button type="button" className="button" onClick={() => onEdit(operation)}>Modifica</button>
      <button type="button" className="button button-quiet" onClick={() => onDuplicate(operation)}>Duplica</button>
      {onDelete ? <button type="button" className="button button-quiet danger-text" onClick={() => onDelete(operation)}>Togli</button> : null}
      <span className="muted small">{operation.imported
        ? "Importata: se la modifichi, un nuovo import della stessa riga te la mostra come «cambiata» e chiede quale tenere."
        : "Registrata a mano."}</span>
    </div>
  </div>;
}

function ExportPanel({ years, count, venues, assets, onClose }: { years: number[]; count: number; venues: number; assets: number; onClose: () => void }) {
  const [kind, setKind] = useState<"registry" | "report">("registry");
  const [year, setYear] = useState("");
  const [notes, setNotes] = useState(true);
  const href = useMemo(() => cryptoExportUrl(kind, year, notes), [kind, year, notes]);
  return <SidePanel title="Esporta" onClose={onClose}
    footer={<>
      <span className="op-footer-note" />
      <button type="button" className="button button-quiet" onClick={onClose}>Annulla</button>
      <a className="button button-primary" href={href} download onClick={() => window.setTimeout(onClose, 300)}><Icon name="download" />Scarica</a>
    </>}>
    <div className="panel-form">
      <div className="radio-list" role="radiogroup" aria-label="Che cosa esportare">
        <label className={`choice${kind === "registry" ? " on" : ""}`}>
          <input type="radio" name="export-kind" checked={kind === "registry"} onChange={() => setKind("registry")} />
          <b>Il registro, nel formato di scambio</b>
          <span className="sub">Un file <span className="mono">crypto-registry/1</span> (JSON): venue, asset, operazioni, strati di apertura e anni dichiarati. Si reimporta con Importa, qui o in un'altra installazione: è la strada dalla sandbox all'app di casa e la copia dei tuoi dati.</span>
        </label>
        <label className={`choice${kind === "report" ? " on" : ""}`}>
          <input type="radio" name="export-kind" checked={kind === "report"} onChange={() => setKind("report")} />
          <b>Il rapporto di controllo</b>
          <span className="sub">Un file più piccolo per un controllo in sviluppo senza mandare il registro: saldi del registro per venue e asset, differenze con i saldi letti, operazioni da controllare.</span>
        </label>
      </div>
      {kind === "registry" ? <div className="form-sect">
        <div className="sect-label">Che cosa</div>
        <label className="field-stack compact-field"><span>Periodo</span>
          <select value={year} onChange={(event) => setYear(event.target.value)}>
            <option value="">Tutto il registro</option>
            {years.map((item) => <option key={item} value={item}>Solo il {item}</option>)}
          </select>
          <small className="field-hint">un anno solo non porta gli strati di apertura</small>
        </label>
        <Switch checked={notes} onChange={setNotes}><span className="switch-text">Note e motivi<span className="sub">Spento, le operazioni viaggiano senza testo libero.</span></span></Switch>
      </div> : null}
      <p className="note-box"><Icon name="lock" size={16} /><span><b>Non viaggiano:</b> chiavi API, xpub e indirizzi dei wallet, fotografie dei saldi. Nell'altra installazione venue e chiavi si ricollegano a mano.</span></p>
      {kind === "registry" ? <div className="recap">
        <div className="recap-title">Nel file</div>
        <div><span>Operazioni</span><span className="figure">{year ? "quelle dell'anno" : count.toLocaleString("it-IT")}</span></div>
        <div><span>Venue · asset</span><span className="figure">{venues} · {assets}</span></div>
        <div><span className="muted">Andata e ritorno</span><span className="ok">esportare e reimportare ridà lo stesso file</span></div>
      </div> : null}
    </div>
  </SidePanel>;
}
