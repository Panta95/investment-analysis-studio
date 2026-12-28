import { FormEvent, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { allTransactionsExportUrl, deletePortfolio, getRealPortfoliosOverview, updatePortfolio } from "../api/portfolios";
import { useAuth } from "../auth/AuthContext";
import { useConfirm } from "../components/ConfirmDialog";
import PageSkeleton from "../components/PageSkeleton";
import { RefreshPanel } from "../components/RefreshPanel";
import SegmentedControl from "../components/SegmentedControl";
import { portfolioColor } from "../components/WealthView";
import { SignedFigure } from "../components/ui/Figure";
import Icon from "../components/ui/Icon";
import { PageHead } from "../components/ui/Layout";
import { MoreMenu } from "../components/ui/Menu";
import { PricesPill } from "../components/ui/Pill";
import SidePanel, { PanelFormActions } from "../components/ui/SidePanel";
import { GuideHelp } from "../guide/GuideHelp";
import { useHistoryRefresh } from "../history/HistoryProvider";
import { QUOTES_UPDATED, useRefresh } from "../hooks/useRefresh";
import { errorMessage, formatCurrency, plural } from "../lib/format";
import type { RealPortfolioCard, RealPortfoliosOverview } from "../types/portfolio";
import PortfolioCard from "./portfolios/PortfolioCard";
import NewPortfolioPanel from "./portfolios/NewPortfolioPanel";
import { sortCards, type SortKey } from "./portfolios/model";
import "../styles/portfolios.css";

/**
 * I portafogli reali come card di lavoro. La Panoramica li confronta già in
 * righe; qui ognuno dice che cosa c'è da fare e porta all'azione. I portafogli
 * ipotetici e i benchmark stanno nei Modelli.
 */
export default function PortfoliosPage() {
  const confirm = useConfirm();
  const { canDelete } = useAuth();
  const [overview, setOverview] = useState<RealPortfoliosOverview | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [sortBy, setSortBy] = useState<SortKey>("work");
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<RealPortfolioCard | null>(null);
  const refresh = useRefresh();
  const holdings = useRefresh();
  // Quale portafoglio si sta aggiornando ("all" dal menu della testata).
  const [refreshing, setRefreshing] = useState<string | null>(null);

  const sequence = useRef(0);
  async function load() {
    const ticket = ++sequence.current;
    setError("");
    try {
      const result = await getRealPortfoliosOverview();
      if (ticket === sequence.current) setOverview(result);
    } catch (currentError) {
      if (ticket === sequence.current) setError(errorMessage(currentError));
    }
  }
  useHistoryRefresh(() => { void load(); });
  useEffect(() => {
    void load();
    const reload = () => void load();
    window.addEventListener(QUOTES_UPDATED, reload);
    return () => { sequence.current++; window.removeEventListener(QUOTES_UPDATED, reload); };
  }, []);

  async function runRefresh(scope: string, kind: "prices" | "holdings") {
    setRefreshing(scope);
    setMessage("");
    const request = scope === "all" ? { wealth: true } : { portfolio_ids: [scope] };
    const summary = kind === "holdings"
      ? await holdings.run(request, { targets: ["holdings"] })
      : await refresh.run(request);
    setRefreshing(null);
    if (summary) await load();
  }

  async function remove(card: RealPortfolioCard) {
    const confirmed = await confirm({
      title: "Elimina portafoglio",
      message: `Vuoi eliminare definitivamente "${card.name}"? Spariscono ${card.transaction_count
        ? `le sue ${plural(card.transaction_count, "operazione", "operazioni")} e i movimenti che hanno generato${card.account_name ? ` su ${card.account_name}` : ""}; gli altri movimenti del conto restano`
        : "le sue impostazioni; il conto resta com'è"}.`,
      confirmLabel: "Elimina",
      danger: true,
    });
    if (!confirmed) return;
    setError("");
    try {
      await deletePortfolio(card.id);
      setMessage(`Portafoglio "${card.name}" eliminato.`);
      await load();
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }

  if (!overview) {
    return <main className="workspace-page">
      {error ? <div className="error-banner">{error}</div> : <PageSkeleton tiles={0} rows={4} />}
    </main>;
  }

  const cards = overview.portfolios;
  // Il colore di un portafoglio è lo stesso in tutta la app: l'ordine di creazione.
  const colors = new Map(cards.map((card) => [card.id, portfolioColor(card.color_index)]));
  const todo = cards.reduce((sum, card) => sum + card.todo.length, 0);
  const busy = refresh.running || holdings.running;

  return <main className="workspace-page">
    <section className="page-section portfolios-page">
      <PageHead eyebrow="Patrimonio" title="Portafogli" help={<GuideHelp topic="creare-portafoglio" />}
        meta={<>
          <span>{plural(cards.length, "portafoglio reale", "portafogli reali")}{overview.account_count ? ` su ${plural(overview.account_count, "conto", "conti")}` : ""}</span>
          {cards.length ? <>
            <span>Valore <b className="figure pf-strong">{formatCurrency(overview.market_value)}</b></span>
            <span>Non realizzato <SignedFigure value={overview.unrealized_pnl} /></span>
          </> : null}
          <span>Portafogli ipotetici e benchmark stanno nei <Link to="/models">Modelli</Link></span>
        </>}
        actions={<>
          <PricesPill asOf={overview.prices_as_of} />
          <button className="button button-primary" type="button" onClick={() => setCreating(true)}><Icon name="plus" />Nuovo portafoglio</button>
          <MoreMenu label="Altre azioni sui portafogli" items={[
            { label: "Esporta le operazioni di tutti i portafogli", hint: "CSV, con la colonna del portafoglio", icon: "download",
              disabled: !cards.some((card) => card.transaction_count), onSelect: () => { window.location.href = allTransactionsExportUrl(); } },
            { label: "Aggiorna i prezzi di tutti i portafogli", hint: "come nella Panoramica", icon: "refresh", disabled: busy,
              onSelect: () => void runRefresh("all", "prices") },
          ]} />
        </>} />

      {error ? <div className="error-banner">{error}</div> : null}
      {message ? <div className="status-banner">{message}</div> : null}
      <RefreshPanel state={refresh} />
      <RefreshPanel state={holdings} variant="holdings" />

      {cards.length ? <div className="pf-sort-row">
        <span>{todo ? <><b>{plural(todo, "cosa da fare", "cose da fare")}</b> in {plural(cards.filter((card) => card.todo.length).length, "portafoglio", "portafogli")}</> : "Niente da fare: tutto in ordine"}</span>
        <span className="pf-sort">Ordina <SegmentedControl small ariaLabel="Ordina i portafogli" value={sortBy} onChange={(value) => setSortBy(value as SortKey)}
          options={[{ value: "work", label: "Da fare prima" }, { value: "value", label: "Valore" }, { value: "name", label: "Nome" }]} /></span>
      </div> : null}

      {!cards.length ? <div className="card pf-empty">
        <h2>Nessun portafoglio reale</h2>
        <p>Un portafoglio reale raccoglie le operazioni sui titoli e usa la liquidità di un conto.{overview.euro_account_count
          ? " Crealo e collegalo al conto dell'intermediario."
          : <> Per cominciare serve un conto in euro: <Link to="/accounts?create=1">Crea conto</Link></>}</p>
      </div> : null}

      <div className="pf-cards">
        {sortCards(cards, sortBy).map((card) => <PortfolioCard key={card.id} card={card} color={colors.get(card.id)!}
          refreshing={refreshing === card.id || (busy && refreshing === "all")}
          onRefresh={(kind) => void runRefresh(card.id, kind)} onEdit={() => setEditing(card)}
          onDelete={canDelete ? () => void remove(card) : undefined} />)}
        <button className="new-card pf-new-card" type="button" onClick={() => setCreating(true)}>
          <Icon name="plus" size={20} />Nuovo portafoglio
          <span className="small">Collegato a un conto in euro per la liquidità</span>
        </button>
      </div>

      {creating ? <NewPortfolioPanel onClose={() => setCreating(false)} /> : null}
      {editing ? <DetailsPanel card={editing} onClose={() => setEditing(null)} onSaved={async (name) => {
        setEditing(null);
        setMessage(`Portafoglio "${name}" aggiornato.`);
        await load();
      }} /> : null}
    </section>
  </main>;
}

/** Nome e descrizione di un portafoglio, senza entrarci. */
function DetailsPanel({ card, onClose, onSaved }: {
  card: RealPortfolioCard;
  onClose: () => void;
  onSaved: (name: string) => Promise<void>;
}) {
  const [name, setName] = useState(card.name);
  const [description, setDescription] = useState(card.description ?? "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) { setError("Inserisci un nome."); return; }
    setSaving(true);
    setError("");
    try {
      await updatePortfolio(card.id, { name: name.trim(), description: description.trim() || null });
      await onSaved(name.trim());
    } catch (currentError) {
      setError(errorMessage(currentError));
      setSaving(false);
    }
  }

  return <SidePanel title={`Modifica ${card.name}`} onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit}>
      <label className="field-stack compact-field">
        <span>Nome</span>
        <input value={name} onChange={(event) => setName(event.target.value)} maxLength={160} />
      </label>
      <label className="field-stack compact-field">
        <span>Descrizione</span>
        <input value={description} onChange={(event) => setDescription(event.target.value)} maxLength={2000} placeholder="Facoltativa" />
      </label>
      {error ? <div className="error-banner">{error}</div> : null}
      <PanelFormActions submit="Salva" disabled={saving} onCancel={onClose} />
    </form>
  </SidePanel>;
}
