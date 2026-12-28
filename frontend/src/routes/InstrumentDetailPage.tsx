import { CardDeletionDialog } from "../components/CardLifecycle";
import { useHistoryVersion } from "../history/HistoryProvider";
import { QUOTES_UPDATED } from "../hooks/useRefresh";
import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";

import { PriceValidationDetails } from "../components/PriceValidationDetails";
import { percentToExpenseRatio } from "../lib/instrumentDisplay";

import {
  getInstrumentCard,
  getInstrumentUsage,
  getCardMarket,
  getCardPosition,
  getInstrumentCardQuote,
  getPrivateCardNote,
  refreshInstrumentCardMetadata,
  refreshInstrumentCardPrices,
  refreshInstrumentHoldings,
  updateInstrumentCard
} from "../api/instruments";
import { listPortfolios } from "../api/portfolios";
import { useAuth } from "../auth/AuthContext";
import Caveat from "../components/Caveat";
import CreationNotice from "../components/CreationNotice";
import { useConfirm } from "../components/ConfirmDialog";
import { emptyToNull, errorMessage, formatDate, numberOrDefault, numberOrNull } from "../lib/format";
import type {
  CardMarket,
  CardPosition,
  InstrumentCardDetail,
  InstrumentCardStatus,
  InstrumentCardUpdatePayload
} from "../types/instrument";
import type { PriceRefreshResult } from "../types/market";
import WarnStrip from "../components/ui/WarnStrip";
import InstrumentHead, { type InstrumentView } from "./instrument-detail/InstrumentHead";
import OverviewTab from "./instrument-detail/OverviewTab";
import { useAsyncResource } from "../hooks/useAsyncResource";
import QuoteChart from "./instrument-detail/QuoteChart";
import { checkLabel } from "./instruments/model";
import InstrumentComposition from "./instrument-detail/InstrumentComposition";
import DetailsTab from "./instrument-detail/DetailsTab";
import InstrumentEditor from "./instrument-detail/InstrumentEditor";
import ReplacePanel from "./instrument-detail/ReplacePanel";
import PricesTab from "./instrument-detail/PricesTab";
import TaxTab from "./instrument-detail/TaxTab";
import {
  EMPTY_HOLDINGS_FORM,
  EditState,
  HoldingsFormState,
  cardToEdit,
  hasFixedYieldTerms,
  hasMaturity,
  preferredHoldingsUrl
} from "./instrument-detail/model";

export default function InstrumentDetailPage() {
  const { cardId } = useParams();
  const navigate = useNavigate();
  const [deleting, setDeleting] = useState(false);
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedView = searchParams.get("view") || "overview";
  const [editing, setEditing] = useState(false);
  // "Sostituisci nei miei utilizzi": aperto, con il listing scelto se arriva da una riga.
  const [replacing, setReplacing] = useState<{ target?: string } | null>(null);
  function selectView(value: string) {
    const next = new URLSearchParams(searchParams);
    next.set("view", value);
    setSearchParams(next);
  }
  const confirm = useConfirm();
  const { isAdmin } = useAuth();
  const [card, setCard] = useState<InstrumentCardDetail | null>(null);
  const [privateNote, setPrivateNote] = useState("");
  const [edit, setEdit] = useState<EditState | null>(null);
  const [holdingsUrl, setHoldingsUrl] = useState("");
  const [priceLoading, setPriceLoading] = useState(false);
  const [priceRefreshResult, setPriceRefreshResult] = useState<PriceRefreshResult | null>(null);
  // Cambia dopo un aggiornamento dei prezzi: la linguetta Prezzi rilegge fonti e serie.
  const [pricesVersion, setPricesVersion] = useState(0);
  const [market, setMarket] = useState<CardMarket | null>(null);
  const [position, setPosition] = useState<CardPosition | null>(null);
  const [loading, setLoading] = useState(false);
  const [snapshotLoading, setSnapshotLoading] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  // Un aggiornamento riuscito che non ha portato prezzi nuovi non e' un errore (rosso)
  // ne' una conferma (verde): e' un numero con un limite, e nella app quello e' ambra.
  const [notice, setNotice] = useState("");

  useEffect(() => {
    setPriceRefreshResult(null);
    if (!cardId) return;
    void loadCard(cardId);
  }, [cardId]);

  const historyVersion = useHistoryVersion();
  useEffect(() => {
    if (!cardId) return;
    let current = true;
    getInstrumentUsage(cardId).then(usage => {if (current) setCard(value => value?.id === cardId ? {...value, usage} : value);}).catch(e => {if (current) setError(errorMessage(e));});
    void loadMarket(cardId);
    return () => {current = false;};
  }, [cardId, historyVersion]);
  const real = useAsyncResource(() => listPortfolios("real"), [historyVersion]);
  const realPortfolios = real.data?.results ?? [];

  async function loadCard(id: string) {
    setLoading(true);
    setError("");
    try {
      const [payload, personal] = await Promise.all([
        getInstrumentCard(id),
        getPrivateCardNote(id),
      ]);
      setPrivateNote(personal.note);
      setCard(payload);
      setEdit(cardToEdit(payload));
      setHoldingsUrl(preferredHoldingsUrl(payload));
      // La quotazione si legge all'apertura (sparisce "Leggi prezzo corrente"):
      // prima i numeri della cache, poi, se la fonte risponde, quelli di adesso.
      // Obbligazioni e fondi non hanno una quotazione da leggere.
      if (["etf", "stock", "index", "certificate"].includes(payload.instrument_type)) {
        getInstrumentCardQuote(id).then((quote) => {
          if (quote.price != null && !quote.error) void loadMarket(id);
        }).catch(() => undefined);
      }
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setLoading(false);
    }
  }

  async function saveEdit() {
    if (!card || !edit) return;
    setLoading(true);
    setError("");
    setMessage("");
    try {
      const payload: InstrumentCardUpdatePayload = {
        name: emptyToNull(edit.name),
        canonical_symbol: emptyToNull(edit.canonical_symbol),
        yahoo_symbol: emptyToNull(edit.yahoo_symbol),
        issuer: emptyToNull(edit.issuer),
        domicile: emptyToNull(edit.domicile),
        currency: emptyToNull(edit.currency),
        exchange: emptyToNull(edit.exchange),
        quote_type: emptyToNull(edit.quote_type),
        asset_class: emptyToNull(edit.asset_class),
        expense_ratio: percentToExpenseRatio(edit.expense_ratio),
        distribution_policy: emptyToNull(edit.distribution_policy),
        total_return:
          edit.total_return === "unknown" ? null : edit.total_return === "true",
        sector: emptyToNull(edit.sector),
        country: emptyToNull(edit.country),
        description: emptyToNull(edit.description),
        notes: emptyToNull(edit.notes),
        default_category: edit.default_category || null,
      };
      if (card.instrument_type !== "index") {
        payload.isin = emptyToNull(edit.isin);
      }
      if (hasMaturity(card.instrument_type)) {
        payload.maturity_date = emptyToNull(edit.maturity_date);
        payload.redemption_price = numberOrNull(edit.redemption_price);
      }
      if (card.instrument_type === "bond") {
        payload.coupon_rate = numberOrNull(edit.coupon_rate);
        payload.coupon_frequency = edit.coupon_frequency || null;
        payload.issuer_type = edit.issuer_type || null;
        // Vuoto = non lo sappiamo, e allora le quantita' restano frazionarie.
        payload.min_lot = numberOrNull(edit.min_lot);
        payload.issue_date = emptyToNull(edit.issue_date);
        payload.issue_price = numberOrNull(edit.issue_price);
      }
      if (hasFixedYieldTerms(card)) {
        // Cambiare tasso o decorrenza riscrive la serie calcolata dei prezzi.
        payload.fixed_yield = numberOrNull(edit.fixed_yield);
        payload.issue_date = emptyToNull(edit.issue_date);
        payload.issue_price = numberOrNull(edit.issue_price);
      }
      if (card.instrument_type === "certificate") {
        payload.underlying = emptyToNull(edit.underlying);
        payload.certificate_type = emptyToNull(edit.certificate_type);
        payload.capital_barrier_pct = numberOrNull(edit.capital_barrier_pct);
        payload.nominal_value = numberOrNull(edit.nominal_value);
        payload.strike = numberOrNull(edit.strike);
        // Su un certificato il lotto minimo e' un numero di pezzi, non un
        // nominale: senza, il passo resta comunque un pezzo intero.
        payload.min_lot = numberOrNull(edit.min_lot);
      }
      const updated = await updateInstrumentCard(card.id, payload);
      setCard(updated);
      setEdit(cardToEdit(updated));
      setEditing(false);
      setMessage("Scheda aggiornata.");
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setLoading(false);
    }
  }

  async function setCardStatus(status: InstrumentCardStatus) {
    if (!card) return;
    const archived = status === "archived";
    const confirmed = await confirm({
      title: archived ? "Archivia scheda" : "Ripristina scheda",
      message: `Vuoi ${archived ? "archiviare" : "ripristinare"} questa scheda strumento?`,
      confirmLabel: archived ? "Archivia" : "Ripristina",
    });
    if (!confirmed) return;
    setLoading(true);
    setError("");
    setMessage("");
    try {
      const updated = await updateInstrumentCard(card.id, { status });
      setCard(updated);
      setEdit(cardToEdit(updated));
      setMessage(archived ? "Scheda archiviata." : "Scheda ripristinata.");
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setLoading(false);
    }
  }

  async function refreshMetadata() {
    if (!card) return;
    setLoading(true);
    setError("");
    setMessage("");
    try {
      const updated = await refreshInstrumentCardMetadata(card.id);
      setCard(updated);
      setEdit(cardToEdit(updated));
      setMessage(
        updated.instrument_type === "index" ||
          updated.instrument_type === "stock"
          ? "Metadati Yahoo Finance aggiornati."
          : "Dati Morningstar aggiornati.",
      );
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setLoading(false);
    }
  }

  /** Scarica (o carica da CSV) una composizione: dalla testata con i valori
   *  predefiniti, dal pannello di Composizione con quelli scelti. */
  async function refreshHoldings(form: HoldingsFormState = EMPTY_HOLDINGS_FORM): Promise<boolean> {
    if (!card) return false;
    setSnapshotLoading(true);
    setError("");
    setMessage("");
    try {
      const snapshot = await refreshInstrumentHoldings(card.id, {
        source_type: form.source_type,
        provider: form.provider === "auto" ? null : form.provider,
        symbol: emptyToNull(form.symbol),
        download_url: emptyToNull(form.download_url || holdingsUrl),
        csv_text: emptyToNull(form.csv_text),
        file_name: emptyToNull(form.file_name),
        limit: numberOrDefault(form.limit, 10000, 1),
        set_as_selected: form.set_as_selected,
      });
      const updated = await getInstrumentCard(card.id);
      setCard((current) => ({ ...updated, usage: current?.usage ?? updated.usage }));
      // Se il fondo non ha mosso un titolo si ritrova la composizione di prima, e
      // non se ne salva un doppione: dirlo evita di far credere a una novità.
      setMessage(
        snapshot.unchanged
          ? "Composizione invariata: nessuna nuova composizione, resta quella già salvata."
          : "Composizione aggiornata.",
      );
      void loadMarket(card.id);
      return true;
    } catch (currentError) {
      setError(errorMessage(currentError));
      return false;
    } finally {
      setSnapshotLoading(false);
    }
  }

  async function refreshCardPrices(force = false) {
    if (!card) return;
    setPriceLoading(true);
    setPriceRefreshResult(null);
    setError("");
    setMessage("");
    setNotice("");
    try {
      const response = await refreshInstrumentCardPrices(card.id, { force });
      const result = response.results[0];
      if (!result) {
        setMessage("Aggiornamento prezzi completato senza risultati.");
        return;
      }
      setPriceRefreshResult(result);
      // "Righe ricevute" non vuol dire "prezzi nuovi": un titolo che non quota piu'
      // restituisce ancora tutto il suo vecchio storico, e la app diceva "aggiornato".
      // Ora il messaggio lo scrive il backend, che sa se la serie e' avanzata; qui si
      // decide solo con che voce dirlo, e una serie ferma parla in ambra.
      //
      // "skipped" non e' una serie ferma: e' una serie gia' a posto, e non ha
      // nessuna ragione di parlare in ambra. Chi la vuole riscaricare comunque
      // trova "Riscarica tutto lo storico" nel menu di "Aggiorna prezzi".
      if (result.rows_skipped) {
        setMessage("");
        setNotice(`Aggiornamento completato con avvisi. ${result.message ?? ""}`);
      } else if (result.status === "updated" || result.status === "skipped") {
        setMessage(result.message ?? "Prezzi aggiornati.");
        setNotice("");
      } else {
        setMessage("");
        setNotice(result.message ?? "Nessuna quotazione nuova.");
      }
      setPricesVersion((value) => value + 1);
      await loadMarket(card.id);
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setPriceLoading(false);
    }
  }

  const reloadMarket = useCallback(() => { if (cardId) void loadMarket(cardId); }, [cardId]);
  // Un download finito altrove (automazioni, un'altra pagina): la pillola
  // "Prezzo al" e la quotazione si rileggono dalla cache, come nei portafogli.
  useEffect(() => {
    window.addEventListener(QUOTES_UPDATED, reloadMarket);
    return () => window.removeEventListener(QUOTES_UPDATED, reloadMarket);
  }, [reloadMarket]);

  /** Quotazione, rendimenti e avvisi dalla cache, e la tua posizione. */
  async function loadMarket(id: string) {
    const [nextMarket, nextPosition] = await Promise.all([
      getCardMarket(id).catch(() => null),
      getCardPosition(id).catch(() => null),
    ]);
    setMarket(nextMarket);
    setPosition(nextPosition);
    return nextMarket;
  }


  if (loading && !card) {
    return (
      <main className="workspace-page">
        <div className="panel-surface">Caricamento scheda.</div>
      </main>
    );
  }

  if (error && !card) {
    return (
      <main className="workspace-page">
        <div className="error-banner">{error}</div>
      </main>
    );
  }

  if (!card || !edit) {
    return null;
  }

  const hasHoldings =
    card.instrument_type === "etf" || card.instrument_type === "fund";
  const view = [
    "tax",
    "overview",
    "prices",
    "details",
    ...(hasHoldings ? ["composition"] : []),
  ].includes(requestedView)
    ? requestedView
    : "overview";

  const checks = market?.checks ?? [];
  const strip = checks.filter((check) => check.kind !== "card_review").map((check) => {
    if (check.kind === "suspect_prices") return <><strong>{checkLabel(check)}.</strong> L'ultimo salto sospetto è del {formatDate(check.date)}: la serie salta e torna indietro il giorno dopo. Finché resta, entra in rendimenti e volatilità.</>;
    if (check.kind === "stale_price") return <><strong>Prezzo fermo al {formatDate(check.date)}.</strong> Le altre schede hanno prezzi più recenti: se non quota più, registra il rimborso o la vendita.</>;
    if (check.kind === "stale_holdings") return <><strong>Composizione al {formatDate(check.date)}.</strong> Settori, paesi e valute di questo fondo sono quelli di allora.</>;
    return <><strong>Nessun prezzo salvato.</strong> Aggiorna i prezzi per vedere quotazione e rendimenti.</>;
  });
  const stripView: InstrumentView | null = checks.some((check) => check.kind === "suspect_prices" || check.kind === "stale_price" || check.kind === "no_prices")
    ? "prices" : checks.some((check) => check.kind === "stale_holdings") ? "composition" : null;

  return (
    <main className="workspace-page">
      <section className="page-section instrument-page">
        <InstrumentHead card={card} market={market} position={position} portfolios={realPortfolios} isAdmin={isAdmin}
          busy={priceLoading || loading || snapshotLoading} view={view as InstrumentView} onView={selectView}
          actions={{
            refreshPrices: (force) => void refreshCardPrices(force),
            refreshHoldings: () => void refreshHoldings(),
            refreshMetadata: () => void refreshMetadata(),
            toggleArchive: () => void setCardStatus(card.status === "archived" ? "active" : "archived"),
            remove: () => setDeleting(true),
            replace: () => setReplacing({}),
          }} />
        {deleting && <CardDeletionDialog card={card} onClose={() => setDeleting(false)} onDeleted={() => navigate("/instruments")} />}
        {error ? <div className="error-banner">{error}</div> : null}
        {real.error ? <div className="error-banner">{real.error}</div> : null}
        <CreationNotice />
        {message ? <div className="status-banner">{message}</div> : null}
        {notice ? <Caveat kind="limit">{notice}</Caveat> : null}
        {priceRefreshResult ? <section aria-label="Esito aggiornamento prezzi"><PriceValidationDetails data={priceRefreshResult} /></section> : null}
        {strip.length && stripView !== view ? <WarnStrip items={strip}
          action={stripView ? <button type="button" className="link-action" onClick={() => selectView(stripView)}>Controlla</button> : null} /> : null}

        <div className="instrument-section" data-view={view}>
          {view === "overview" ? <OverviewTab card={card} market={market} position={position} onView={selectView}
            note={privateNote} onNoteSaved={setPrivateNote}
            chart={card.instrument_type === "index"
              ? <QuoteChart key={card.id} cardId={card.id} bond={false} />
              : <QuoteChart key={card.id} cardId={card.id} bond={card.instrument_type === "bond"}
                redemption={market?.bond?.redemption} maturity={market?.bond?.maturity_date} />} /> : null}
          {view === "tax" && <TaxTab key={card.id} card={card} position={position} />}
          {view === "composition" ? <InstrumentComposition card={card} isAdmin={isAdmin} downloading={snapshotLoading}
            onRefresh={refreshHoldings}
            onCardChange={(updated) => setCard((current) => ({ ...updated, usage: current?.usage ?? updated.usage }))} /> : null}
          {view === "prices" ? <PricesTab key={card.id} card={card} isAdmin={isAdmin} reloadKey={pricesVersion} onChanged={reloadMarket} /> : null}
          {view === "details" ? <DetailsTab card={card} isAdmin={isAdmin} busy={loading}
            onEdit={() => { setEdit(cardToEdit(card)); setEditing(true); }}
            onReread={() => void refreshMetadata()}
            onReplace={(target) => setReplacing({ target })}
            onArchive={() => void setCardStatus(card.status === "archived" ? "active" : "archived")}
            onDelete={() => setDeleting(true)} /> : null}
          {editing && isAdmin ? <InstrumentEditor edit={edit} patchEdit={patchEdit} card={card} loading={loading}
            onClose={() => setEditing(false)} saveEdit={saveEdit} /> : null}
          {replacing ? <ReplacePanel card={card} initialTarget={replacing.target} onClose={() => setReplacing(null)} /> : null}
        </div>
      </section>
    </main>
  );

  function patchEdit(patch: Partial<EditState>) {
    setEdit((current) => (current ? { ...current, ...patch } : current));
  }
}
