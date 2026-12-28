import { FormEvent, ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import {
  checkInstrumentCardConflict,
  createInstrumentCard,
  lookupEquityIsin,
  previewInstrumentCard,
  refreshInstrumentCardPrices,
  refreshInstrumentHoldings,
  searchInstrumentCards,
  searchInstruments
} from "../api/instruments";
import SegmentedControl from "../components/SegmentedControl";
import Icon from "../components/ui/Icon";
import { Card, PageHead } from "../components/ui/Layout";
import WarnStrip from "../components/ui/WarnStrip";
import { todayIsoDate } from "../lib/dates";
import { emptyToNull, errorMessage, formatDate, numberOrNull } from "../lib/format";
import type {
  HoldingsDownloadPolicy,
  InstrumentCardConflictDetail,
  InstrumentCardCreatePayload,
  InstrumentCardDetail,
  InstrumentSearchResult
} from "../types/instrument";
import type { SearchResult } from "../types/market";
import type { CategoryId } from "../types/organization";
import {
  CATEGORY_FIELD,
  draftValue,
  FIELD_GROUPS,
  FieldSource,
  FieldSpec,
  HOLDINGS_FIELD,
  HOLDINGS_OPTIONS,
  missingLabels,
  SOURCE_LABELS,
  suggestCategory,
  TYPE_OPTIONS
} from "./instrument-create/fields";
import {
  BondFormState,
  CardFormState,
  CertificateFormState,
  CreateMode,
  draftToForm,
  EMPTY_BOND_FORM,
  EMPTY_CERTIFICATE_FORM,
  EMPTY_FORM,
  EMPTY_INDEX_FORM,
  EMPTY_STOCK_FORM,
  EMPTY_UNLISTED_FORM,
  formToCreatePayload,
  formToManualFields,
  guessTotalReturn,
  IndexFormState,
  indexRank,
  instrumentCardConflict,
  isIsinLike,
  percent,
  StockFormState,
  stockRank,
  UnlistedFormState
} from "./instrument-create/model";
import SourcedField from "./instrument-create/SourcedField";
import useSecurityLookup, { normalizedSecurityIsin, securityDraftPayload } from "./instrument-create/useSecurityLookup";

type Conflict = Pick<InstrumentCardConflictDetail, "code" | "message" | "existing_cards">;
type Sources = Partial<Record<CreateMode, Record<string, FieldSource>>>;

/** Un risultato della ricerca, uniforme fra Morningstar e Yahoo. */
interface ResultRow { key: string; title: string; currency: string; detail: string; conflict?: Conflict["code"] }

const blocking = (conflict: Conflict | null) => Boolean(conflict && conflict.code !== "same_instrument_other_listing");

function listingLabel(card: Conflict["existing_cards"][number]) {
  const symbol = card.canonical_symbol || card.yahoo_symbol || card.isin;
  return `${card.name ?? "Scheda"}${card.exchange ? ` su ${card.exchange}` : ""}${symbol ? ` (${symbol})` : ""}`;
}

export default function InstrumentCreatePage() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const listingOf = params.get("listingOf") || "";
  const listingReturn = /^[a-zA-Z0-9-]+$/.test(listingOf) ? `/instruments/${listingOf}` : "";
  const importIsin = params.get("isin") || "";
  const importName = params.get("name") || "";
  // La valuta del documento importato (un titolo in dollari), se non è l'euro.
  const importCurrency = /^[A-Z]{3}$/.test(params.get("currency") || "") ? params.get("currency")! : "";
  const imported = { isin: importIsin, name: importName, ...(importCurrency ? { currency: importCurrency } : {}) };
  const requestedReturn = params.get("returnTo") || "";
  const importReturn = /^\/portfolios\/real\/[a-zA-Z0-9-]+\/imports\?batch=[a-zA-Z0-9-]+$/.test(requestedReturn) ? requestedReturn : "";
  const returnTo = listingReturn || importReturn;

  const [mode, setMode] = useState<CreateMode>("isin");
  const [queries, setQueries] = useState<Partial<Record<CreateMode, string>>>({ isin: importIsin, stock: importIsin });
  const query = queries[mode] ?? "";
  const [sources, setSources] = useState<Sources>({});
  // Le provenienze correnti per le risposte asincrone (anteprima del fondo),
  // che altrimenti leggerebbero quelle del momento in cui sono partite.
  const sourcesRef = useRef(sources);
  sourcesRef.current = sources;
  const [categoryChoice, setCategoryChoice] = useState<CategoryId | "" | null>(null);

  const [form, setForm] = useState<CardFormState>(EMPTY_FORM);
  const [fundResults, setFundResults] = useState<InstrumentSearchResult[] | null>(null);
  const [selectedFund, setSelectedFund] = useState<InstrumentSearchResult | null>(null);
  const [stockForm, setStockForm] = useState<StockFormState>({ ...EMPTY_STOCK_FORM, ...imported });
  const [stockResults, setStockResults] = useState<SearchResult[] | null>(null);
  const [indexForm, setIndexForm] = useState<IndexFormState>(EMPTY_INDEX_FORM);
  const [indexResults, setIndexResults] = useState<SearchResult[] | null>(null);
  const [unlistedForm, setUnlistedForm] = useState<UnlistedFormState>({ ...EMPTY_UNLISTED_FORM, ...(importName ? { name: importName } : {}) });
  const [warnings, setWarnings] = useState<Partial<Record<CreateMode, string[]>>>({});
  const [resultConflicts, setResultConflicts] = useState<Record<string, Conflict["code"]>>({});

  const bondLookup = useSecurityLookup<BondFormState>("bond", { ...EMPTY_BOND_FORM, ...imported }, EMPTY_BOND_FORM, mode === "bond");
  const certificateLookup = useSecurityLookup<CertificateFormState>("certificate", { ...EMPTY_CERTIFICATE_FORM, ...imported }, EMPTY_CERTIFICATE_FORM, mode === "certificate");
  const securityLookup = mode === "bond" ? bondLookup : mode === "certificate" ? certificateLookup : null;

  // Il passo in corso nelle chiamate lente (Morningstar può impiegare decine di
  // secondi): senza, il pulsante si spegne e basta.
  const [busyStep, setBusyStep] = useState("");
  const [searchError, setSearchError] = useState("");
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState<Conflict | null>(null);
  const previewTicket = useRef(0);
  const busy = Boolean(busyStep) || Boolean(securityLookup?.loading);
  const typeOption = TYPE_OPTIONS.find((option) => option.value === mode)!;

  // ---------------------------------------------------------------- valori
  function rawValue(key: string): string {
    if (mode === "isin") return String((form as unknown as Record<string, unknown>)[key] ?? "");
    if (mode === "stock") return (stockForm as unknown as Record<string, string>)[key] ?? "";
    if (mode === "index") return (indexForm as unknown as Record<string, string>)[key] ?? "";
    if (mode === "unlisted") return (unlistedForm as unknown as Record<string, string>)[key] ?? "";
    return (securityLookup!.form as unknown as Record<string, string>)[key] ?? "";
  }

  const suggestion = suggestCategory(mode, mode === "isin" ? `${form.asset_class} ${form.name}` : mode === "index" ? indexForm.name
    : mode === "unlisted" ? unlistedForm.name : "");
  const category: CategoryId | "" = categoryChoice ?? suggestion;

  function valueOf(field: FieldSpec): string {
    if (field.key === CATEGORY_FIELD) return category;
    if (field.key === HOLDINGS_FIELD) return form.holdings_download_policy;
    if (field.fromDraft) return draftValue(securityLookup?.draft ?? null, field.key);
    return rawValue(field.key);
  }

  function sourceOf(field: FieldSpec): string | undefined {
    if (field.key === CATEGORY_FIELD) return categoryChoice === null ? SOURCE_LABELS.suggested : SOURCE_LABELS.manual;
    if (securityLookup) {
      if (securityLookup.isEdited(field.key)) return SOURCE_LABELS.manual;
      const draft = securityLookup.draft;
      if (!draft) return field.key === "isin" ? SOURCE_LABELS.search : SOURCE_LABELS.manual;
      const source = draft.field_sources?.[field.key];
      if (source && source in SOURCE_LABELS) return SOURCE_LABELS[source as FieldSource];
      if (field.key === "isin") return SOURCE_LABELS.search;
      return field.fromDraft ? SOURCE_LABELS.borsaitaliana : undefined;
    }
    const source = sources[mode]?.[field.key];
    return source ? SOURCE_LABELS[source] : SOURCE_LABELS.manual;
  }

  function setValue(field: FieldSpec, value: string) {
    if (field.key === CATEGORY_FIELD) { setCategoryChoice(value as CategoryId | ""); return; }
    if (field.key === HOLDINGS_FIELD) { setForm((current) => ({ ...current, holdings_download_policy: value as HoldingsDownloadPolicy })); return; }
    setError("");
    if (securityLookup) { securityLookup.patch({ [field.key]: value } as never); return; }
    setSources((current) => ({ ...current, [mode]: { ...current[mode], [field.key]: "manual" } }));
    if (mode === "isin") setForm((current) => ({ ...current, [field.key]: value }));
    else if (mode === "stock") setStockForm((current) => ({ ...current, [field.key]: value }));
    else if (mode === "unlisted") setUnlistedForm((current) => ({ ...current, [field.key]: value }));
    else setIndexForm((current) => ({ ...current, [field.key]: value }));
  }

  /** I campi riempiti dalla fonte, con la loro provenienza; azzera le precedenti. */
  function markSources(target: CreateMode, values: Record<string, unknown>, source: FieldSource, reset = false) {
    setSources((current) => {
      const next: Record<string, FieldSource> = reset ? {} : { ...current[target] };
      for (const [key, value] of Object.entries(values)) {
        if (value != null && value !== "" && next[key] !== "manual") next[key] = source;
      }
      return { ...current, [target]: next };
    });
  }

  // ------------------------------------------------------- già in archivio
  const identity = useMemo(() => {
    if (mode === "isin") {
      if (!form.isin.trim()) return null;
      return { instrument_type: "etf", isin: form.isin, morningstar_security_id: emptyToNull(form.morningstar_security_id),
        canonical_symbol: emptyToNull(form.canonical_symbol), exchange: emptyToNull(form.exchange), currency: emptyToNull(form.currency) };
    }
    if (mode === "stock") {
      if (!stockForm.symbol.trim() && !stockForm.isin.trim()) return null;
      return { instrument_type: "stock", isin: emptyToNull(stockForm.isin), yahoo_symbol: emptyToNull(stockForm.symbol), canonical_symbol: emptyToNull(stockForm.symbol) };
    }
    if (mode === "index") return indexForm.symbol.trim() ? { instrument_type: "index", yahoo_symbol: indexForm.symbol } : null;
    // Senza ISIN il doppione per nome lo rifiuta la creazione.
    if (mode === "unlisted") return null;
    const isin = normalizedSecurityIsin(securityLookup!.form.isin);
    return isIsinLike(isin) ? { instrument_type: mode, isin } : null;
  }, [mode, form.isin, form.morningstar_security_id, form.canonical_symbol, form.exchange, form.currency,
    stockForm.isin, stockForm.symbol, indexForm.symbol, securityLookup?.form.isin]);
  const identityKey = JSON.stringify(identity);

  useEffect(() => {
    setConflict(null);
    if (!identity) return;
    let live = true;
    const timer = window.setTimeout(() => {
      checkInstrumentCardConflict(identity)
        .then((payload) => { if (live) setConflict(payload.conflict); })
        .catch(() => undefined); // Un aiuto: la creazione ricontrolla comunque.
    }, 300);
    return () => { live = false; window.clearTimeout(timer); };
  }, [identityKey]);

  async function markResultConflicts(rows: { key: string; request: Parameters<typeof checkInstrumentCardConflict>[0] }[]) {
    const found = await Promise.all(rows.map(async (row) => {
      try { return [row.key, (await checkInstrumentCardConflict(row.request)).conflict?.code] as const; }
      catch { return [row.key, undefined] as const; }
    }));
    setResultConflicts((current) => {
      const next = { ...current };
      for (const [key, code] of found) if (code) next[key] = code;
      return next;
    });
  }

  // ---------------------------------------------------------------- ricerca
  const fundKey = (result: InstrumentSearchResult) => `ms:${result.source}-${result.item_range}-${result.morningstar_security_id ?? result.symbol ?? result.name}`;
  const yahooKey = (result: SearchResult) => `y:${mode}:${result.symbol}`;

  async function handleSearch(event: FormEvent) {
    event.preventDefault();
    setSearchError("");
    setError("");
    if (securityLookup) { void securityLookup.search(); return; }
    const text = query.trim();
    if (!text) return;
    setWarnings((current) => ({ ...current, [mode]: [] }));
    try {
      if (mode === "isin") {
        setBusyStep("Cerco i listing su Morningstar… La prima volta, o con i cookie scaduti, può aprirsi una finestra del browser.");
        // 20, il massimo: gli ETF più diffusi quotano su più di 10 borse e con
        // una finestra stretta mancava proprio Borsa Italiana.
        const payload = await searchInstrumentCards(text, 20);
        setFundResults(payload.results);
        setWarnings((current) => ({ ...current, isin: payload.warnings }));
        void markResultConflicts(payload.results.map((result) => ({ key: fundKey(result), request: {
          instrument_type: "etf", isin: result.isin ?? (isIsinLike(text) ? text : null), morningstar_security_id: result.morningstar_security_id,
          canonical_symbol: result.symbol, exchange: result.exchange, currency: result.currency } })));
        if (payload.results.length === 1) await selectFund(payload.results[0], text);
        else if (!payload.results.length && isIsinLike(text) && !form.isin.trim()) {
          setForm((current) => ({ ...current, isin: text.toUpperCase() }));
          markSources("isin", { isin: text }, "search");
        }
      } else {
        setBusyStep("Cerco su Yahoo Finance…");
        const payload = await searchInstruments("yahoo", text, 10);
        const rank = mode === "stock" ? stockRank : indexRank;
        const sorted = [...payload.results].sort((a, b) => rank(b) - rank(a));
        if (mode === "stock") setStockResults(sorted); else setIndexResults(sorted);
        void markResultConflicts(sorted.map((result) => ({ key: yahooKey(result), request: {
          instrument_type: mode, yahoo_symbol: result.symbol, canonical_symbol: result.symbol } })));
      }
    } catch (reason) {
      setSearchError(errorMessage(reason));
    } finally {
      setBusyStep("");
    }
  }

  async function selectFund(result: InstrumentSearchResult, searched = query.trim()) {
    setSelectedFund(result);
    const values: Partial<CardFormState> = {
      primary_identifier: result.isin || searched,
      primary_identifier_type: "isin",
      canonical_symbol: result.symbol ?? "",
      isin: result.isin ?? (isIsinLike(searched) ? searched.toUpperCase() : ""),
      morningstar_security_id: result.morningstar_security_id ?? "",
      morningstar_performance_id: result.morningstar_performance_id ?? "",
      morningstar_fund_id: result.morningstar_fund_id ?? "",
      morningstar_master_portfolio_id: result.morningstar_master_portfolio_id ?? "",
      morningstar_universe: result.morningstar_universe ?? "",
      name: result.name,
      issuer: result.issuer ?? "",
      currency: result.currency ?? "",
      exchange: result.exchange ?? "",
      quote_type: result.quote_type ?? "",
      domicile: "", asset_class: "", expense_ratio: "", distribution_policy: "", issuer_url: "",
      provider_source: result.source,
      morningstar_item_range: String(result.item_range ?? 0),
      raw_sources: { [result.source]: result.raw || result }
    };
    const next = { ...form, ...values };
    setForm(next);
    markSources("isin", values, "morningstar", true);
    // L'anteprima completa (TER, distribuzione, domicilio) parte da sola.
    const ticket = ++previewTicket.current;
    setBusyStep("Leggo il profilo Morningstar (TER, distribuzione, domicilio)…");
    try {
      const payload = await previewInstrumentCard({
        identifier: next.isin || searched, selected_result: result, include_issuer_links: false,
        manual_fields: formToManualFields(next)
      });
      if (ticket !== previewTicket.current) return;
      setWarnings((current) => ({ ...current, isin: payload.warnings }));
      setForm((current) => {
        const filled = draftToForm(payload.draft, current) as Record<string, unknown>;
        const manual = sourcesRef.current.isin ?? {};
        for (const key of Object.keys(filled)) if (manual[key] === "manual") delete filled[key];
        return { ...current, ...filled } as CardFormState;
      });
      markSources("isin", draftToForm(payload.draft, next), "morningstar");
    } catch (reason) {
      if (ticket === previewTicket.current) setSearchError(errorMessage(reason));
    } finally {
      if (ticket === previewTicket.current) setBusyStep("");
    }
  }

  function selectYahoo(result: SearchResult) {
    if (mode === "index") {
      const total = guessTotalReturn(result.display_name);
      const values = { symbol: result.symbol, name: result.display_name, currency: result.currency ?? "", exchange: result.exchange_name ?? "" };
      setIndexForm((current) => ({ ...current, ...values, total_return: total ?? "unknown" }));
      markSources("index", values, "yahoo", true);
      if (total) markSources("index", { total_return: total }, "suggested");
      return;
    }
    // Yahoo non dà l'ISIN: se la ricerca partiva da un ISIN si eredita, se no
    // si chiede a Morningstar dal ticker.
    const searched = query.trim();
    const searchedIsin = isIsinLike(searched) ? searched.toUpperCase() : "";
    const values = { symbol: result.symbol, name: result.display_name, currency: result.currency ?? "", exchange: result.exchange_name ?? "" };
    setStockForm((current) => ({ ...current, ...values, isin: searchedIsin || "", sector: "", country: "" }));
    markSources("stock", values, "yahoo", true);
    if (searchedIsin) markSources("stock", { isin: searchedIsin }, "search");
    else void lookupEquityIsin(result.symbol, result.display_name).then((payload) => {
      if (!payload.isin) return;
      setStockForm((current) => current.symbol === result.symbol && !current.isin.trim() ? { ...current, isin: payload.isin ?? "" } : current);
      markSources("stock", { isin: payload.isin }, "morningstar");
    }).catch(() => undefined);
  }

  // -------------------------------------------------------------- creazione
  function payloadFor(): InstrumentCardCreatePayload | string {
    if (mode === "isin") {
      if (!form.isin.trim() && !isIsinLike(query)) return "Per creare la scheda serve almeno l'ISIN.";
      return formToCreatePayload(form, query);
    }
    if (mode === "stock") {
      const symbol = stockForm.symbol.trim().toUpperCase();
      const isin = stockForm.isin.trim().toUpperCase();
      if (!symbol || !isin) return "Per creare la scheda servono il ticker Yahoo e l'ISIN.";
      return {
        primary_identifier: isin, primary_identifier_type: "isin", instrument_type: "stock",
        yahoo_symbol: symbol, canonical_symbol: symbol, isin,
        name: emptyToNull(stockForm.name), currency: emptyToNull(stockForm.currency), exchange: emptyToNull(stockForm.exchange),
        sector: emptyToNull(stockForm.sector), country: emptyToNull(stockForm.country), description: emptyToNull(stockForm.description),
        morningstar_item_range: 0, raw_sources: {}, links: []
      };
    }
    if (mode === "index") {
      const symbol = indexForm.symbol.trim().toUpperCase();
      if (!symbol) return "Per creare la scheda serve il ticker Yahoo dell'indice (es. ^GSPC).";
      const payload: InstrumentCardCreatePayload = {
        primary_identifier: symbol, primary_identifier_type: "ticker", instrument_type: "index",
        yahoo_symbol: symbol, canonical_symbol: symbol, isin: null,
        name: emptyToNull(indexForm.name), currency: emptyToNull(indexForm.currency), exchange: emptyToNull(indexForm.exchange),
        description: emptyToNull(indexForm.description), morningstar_item_range: 0, raw_sources: {}, links: []
      };
      if (indexForm.total_return !== "unknown") payload.total_return = indexForm.total_return === "true";
      return payload;
    }
    if (mode === "unlisted") {
      const unlisted = unlistedForm;
      const name = unlisted.name.trim();
      if (!name) return "Per creare la scheda serve il nome dello strumento.";
      const rate = numberOrNull(unlisted.fixed_yield);
      if (rate != null && !unlisted.issue_date) return "Con il rendimento fisso serve la data di decorrenza.";
      return {
        primary_identifier: name, primary_identifier_type: "name", instrument_type: "fund", isin: null,
        name, issuer: emptyToNull(unlisted.issuer), currency: emptyToNull(unlisted.currency.toUpperCase()),
        fixed_yield: rate, issue_date: emptyToNull(unlisted.issue_date), issue_price: numberOrNull(unlisted.issue_price),
        maturity_date: emptyToNull(unlisted.maturity_date), description: emptyToNull(unlisted.description),
        notes: emptyToNull(unlisted.notes), holdings_download_policy: "not_applicable",
        morningstar_item_range: 0, raw_sources: {}, links: []
      };
    }
    const isin = normalizedSecurityIsin(securityLookup!.form.isin);
    if (!isin) return "Per creare la scheda serve almeno l'ISIN.";
    if (mode === "bond") {
      const bond = bondLookup.form;
      return {
        ...securityDraftPayload(bondLookup.draft, isin),
        primary_identifier: isin, primary_identifier_type: "isin", instrument_type: "bond", isin,
        name: emptyToNull(bond.name), currency: emptyToNull(bond.currency), yahoo_symbol: emptyToNull(bond.yahoo_symbol),
        maturity_date: emptyToNull(bond.maturity_date), coupon_rate: numberOrNull(bond.coupon_rate),
        // Null, non un valore preimpostato: la fonte riempie solo i vuoti.
        coupon_frequency: bond.coupon_frequency || null, issuer_type: bond.issuer_type || null,
        redemption_price: numberOrNull(bond.redemption_price), issue_date: emptyToNull(bond.issue_date),
        issue_price: numberOrNull(bond.issue_price), issuer: emptyToNull(bond.issuer), country: emptyToNull(bond.country),
        description: emptyToNull(bond.description), morningstar_item_range: 0,
        raw_sources: bondLookup.draft?.raw_sources ?? {}, links: []
      };
    }
    const certificate = certificateLookup.form;
    return {
      ...securityDraftPayload(certificateLookup.draft, isin),
      primary_identifier: isin, primary_identifier_type: "isin", instrument_type: "certificate", isin,
      name: emptyToNull(certificate.name), currency: emptyToNull(certificate.currency),
      maturity_date: emptyToNull(certificate.maturity_date), issuer: emptyToNull(certificate.issuer),
      description: emptyToNull(certificate.description), morningstar_item_range: 0,
      raw_sources: certificateLookup.draft?.raw_sources ?? {}, links: []
    };
  }

  const prepared = payloadFor();
  const missing = missingLabels(FIELD_GROUPS[mode], valueOf);

  async function handleCreate() {
    if (typeof prepared === "string" || blocking(conflict)) return;
    setError("");
    const kind = mode === "isin" || mode === "unlisted" ? "Scheda" : mode === "stock" ? "Scheda azione" : mode === "bond" ? "Scheda obbligazione"
      : mode === "certificate" ? "Scheda certificato" : "Scheda indice";
    const payload = {
      ...prepared, default_category: category || null,
      // L'avviso del listing multiplo in alto è la conferma.
      ...(conflict?.code === "same_instrument_other_listing" ? { allow_additional_listing: true } : {})
    };
    const holdings = mode === "isin" && (payload.holdings_download_policy ?? "enabled") === "enabled";
    const steps = holdings ? 3 : 2;
    let created: InstrumentCardDetail;
    try {
      setBusyStep(`Passo 1 di ${steps} · Creo la scheda${mode === "isin" ? " e leggo il profilo Morningstar" : ""}…`);
      created = await createInstrumentCard(payload);
    } catch (reason) {
      const found = instrumentCardConflict(reason);
      if (found) setConflict(found);
      setError(found ? found.message : errorMessage(reason));
      setBusyStep("");
      return;
    }
    const problems: string[] = [];
    if (holdings) {
      try {
        setBusyStep("Passo 2 di 3 · Scarico la composizione del fondo… Per un ETF con migliaia di titoli Morningstar può impiegare alcuni minuti.");
        // Lo stesso limite di "Aggiorna composizione": con 500 un ETF ampio
        // nasceva sempre con una composizione parziale.
        await refreshInstrumentHoldings(created.id, { source_type: "morningstar", limit: 10000, set_as_selected: true });
      } catch (reason) {
        problems.push(`composizione: ${errorMessage(reason)}`);
      }
    }
    try {
      setBusyStep(`Passo ${steps} di ${steps} · ${mode === "unlisted" ? "Calcolo i prezzi" : "Scarico lo storico dei prezzi"}…`);
      await refreshInstrumentCardPrices(created.id);
    } catch (reason) {
      problems.push(mode === "isin" ? `prezzi: ${errorMessage(reason)}` : errorMessage(reason));
    }
    setBusyStep("");
    const notice = !problems.length ? ""
      : mode === "isin" ? `Scheda creata. Aggiornamento parziale: ${problems.join(" | ")}`
      : `${kind} creata. Prezzi non scaricati: ${problems.join(" | ")}`;
    // Senza un ritorno (import o listing) si offre di crearne subito un'altra.
    navigate(returnTo || `/instruments/${created.id}`, { state: { creationNotice: notice, createAnother: !returnTo } });
  }

  // ------------------------------------------------------------- risultati
  const results: { rows: ResultRow[]; source: string; selected: string | null; pick: (key: string) => void } | null =
    mode === "isin" ? {
      source: "Morningstar",
      selected: selectedFund ? fundKey(selectedFund) : null,
      rows: (fundResults ?? []).map((result) => ({
        key: fundKey(result),
        title: [result.symbol || result.morningstar_security_id, result.exchange].filter(Boolean).join(" · ") || result.isin || "n.d.",
        currency: result.currency ?? "",
        detail: `${result.name} · corrispondenza ${percent(result.confidence)}`,
        conflict: resultConflicts[fundKey(result)]
      })),
      pick: (key) => { const found = fundResults?.find((result) => fundKey(result) === key); if (found) void selectFund(found); }
    }
    : mode === "stock" || mode === "index" ? {
      source: "Yahoo Finance",
      selected: (mode === "stock" ? stockForm.symbol : indexForm.symbol) ? `y:${mode}:${mode === "stock" ? stockForm.symbol : indexForm.symbol}` : null,
      rows: ((mode === "stock" ? stockResults : indexResults) ?? []).map((result) => ({
        key: yahooKey(result),
        title: [result.symbol, result.exchange_name].filter(Boolean).join(" · "),
        currency: result.currency ?? "",
        detail: [result.display_name, result.quote_type].filter(Boolean).join(" · "),
        conflict: resultConflicts[yahooKey(result)]
      })),
      pick: (key) => { const found = (mode === "stock" ? stockResults : indexResults)?.find((result) => yahooKey(result) === key); if (found) selectYahoo(found); }
    } : null;
  const searched = mode === "isin" ? fundResults !== null : mode === "stock" ? stockResults !== null : indexResults !== null;

  // -------------------------------------------------------------- avvisi
  const existing = conflict?.existing_cards.find((card) => card.id) ?? null;
  const strips = warnings[mode] ?? [];
  const lookupWarnings = securityLookup?.warnings ?? [];
  const draft = securityLookup?.draft ?? null;
  const maturity = securityLookup?.form && "maturity_date" in securityLookup.form ? securityLookup.form.maturity_date : "";

  let barText: ReactNode;
  if (busyStep && !securityLookup?.loading) barText = busyStep;
  else if (error) barText = <span className="draft-bar-error">{error}</span>;
  else if (blocking(conflict)) barText = "Questo listing ha già una scheda: aprila dall'avviso in alto.";
  else if (typeof prepared === "string") barText = <b>{prepared}</b>;
  else if (missing.length) barText = <><b>Da completare: {missing.join(", ")}.</b> Puoi creare la scheda lo stesso e completarla dopo da Anagrafica.</>;
  else if (mode === "unlisted") barText = <><b>Pronto.</b> {unlistedForm.fixed_yield.trim() ? "I prezzi si calcolano dal rendimento fisso subito dopo la creazione." : "Senza rendimento fisso i prezzi si registrano a mano dalla scheda."}</>;
  else barText = <><b>Tutti i campi sono compilati.</b> {mode === "isin" ? "Prezzi e composizione" : "I prezzi"} si scaricano subito dopo la creazione.</>;

  const groups = FIELD_GROUPS[mode];
  const wideForm = !results;

  return (
    <main className="workspace-page">
      <section className="page-section instrument-create">
        <div className="page-band full-bleed">
          <PageHead
            back={{ to: returnTo || "/instruments", label: listingReturn ? "Torna alla scheda" : importReturn ? "Torna all’importazione" : "Strumenti" }}
            title="Nuovo strumento"
            meta={<>
              <span>La scheda sarà condivisa con tutti gli utenti</span>
              <span>i campi si compilano dalla fonte; quelli in ambra mancano</span>
            </>}
          />
        </div>

        {listingReturn ? <WarnStrip tone="info" items={["Nuovo listing dello stesso ISIN. Dopo la creazione torni alla scheda di partenza per spostare i tuoi utilizzi."]} /> : null}
        {importReturn ? <WarnStrip tone="info" items={[`Completa la scheda per ${importName || importIsin}. Dopo la creazione torni alla bozza dell'importazione.`]} /> : null}

        <Card title="Che strumento è">
          <SegmentedControl ariaLabel="Tipo di strumento" value={mode}
            options={TYPE_OPTIONS.map((option) => ({ value: option.value, label: option.label }))}
            onChange={(value) => { setMode(value as CreateMode); setSearchError(""); setError(""); }} />
          {mode === "unlisted" ? null : <form className="create-search" onSubmit={handleSearch}>
            <label className="field-stack">
              <span>{typeOption.searchLabel}</span>
              <input type="search" aria-label={`${typeOption.searchLabel} da cercare`} placeholder={typeOption.placeholder}
                value={securityLookup ? securityLookup.form.isin : query}
                onChange={(event) => securityLookup
                  ? securityLookup.patch({ isin: event.target.value })
                  : setQueries((current) => ({ ...current, [mode]: event.target.value }))} />
            </label>
            <button className="button" type="submit" disabled={busy}><Icon name="search" />Cerca</button>
          </form>}
          <p className="card-lead">{typeOption.hint}</p>
          {busyStep || securityLookup?.loading ? <p className="create-busy" role="status">
            {securityLookup?.loading ? "Cerco l’anagrafica del titolo…" : busyStep}</p> : null}
          {searchError || securityLookup?.error ? <div className="error-banner" role="alert">{searchError || securityLookup?.error}</div> : null}
        </Card>

        {conflict && existing ? (blocking(conflict)
          ? <WarnStrip tone={conflict.code === "listing_identifier_conflict" ? "loss" : "estimate"}
            items={[<><b>{conflict.code === "listing_identifier_conflict" ? "Conflitto di dati." : "Già in archivio."}</b> {listingLabel(existing)} ha già una scheda{conflict.code === "listing_identifier_conflict" ? " con lo stesso identificativo ma uno strumento diverso" : ""}: non se ne crea un doppione.</>]}
            action={<Link className="link-action" to={`/instruments/${existing.id}`}>Apri la scheda</Link>} />
          : <WarnStrip tone="info"
            items={[<>Stesso ISIN già in archivio: {conflict.existing_cards.map(listingLabel).join("; ")}. Puoi creare più listing: ognuno ha la sua scheda, e dalla scheda si spostano i tuoi utilizzi da uno all'altro.</>]}
            action={<Link className="link-action" to={`/instruments/${existing.id}`}>Apri la scheda</Link>} />) : null}
        <WarnStrip items={[...strips, ...lookupWarnings]} />

        {securityLookup && draft ? <Card title="Trovato" aside={<span className="pill pill-measured">{draft.isin}</span>}>
          <p className="create-sources"><Icon name="link" />
            <span>Fonti: {[
              draft.raw_sources.borsaitaliana ? "Borsa Italiana" : null,
              draft.raw_sources.mef ? `archivio MEF${(draft.raw_sources.mef as { as_of?: string }).as_of ? ` del ${formatDate((draft.raw_sources.mef as { as_of: string }).as_of)}` : ""}` : null,
              draft.raw_sources.simpletools ? "simpletoolsforinvestors per emissione e rimborso" : null
            ].filter(Boolean).join(" + ") || "nessuna, compilazione a mano"}. Ogni campo dice da dove viene.</span>
          </p>
          {maturity && maturity <= todayIsoDate() ? <p className="card-lead">Scaduto il {formatDate(maturity)}: puoi inserirlo per ricostruire le operazioni passate; la posizione vale il prezzo di rimborso.</p> : null}
        </Card> : null}

        <div className={wideForm ? "create-stack" : "create-grid"}>
          {results ? <Card title="Risultati" aside={searched ? `${results.rows.length} · ${results.source}` : results.source}>
            {results.rows.length ? <div className="create-results">
              {results.rows.map((row) => <button key={row.key} type="button" className="create-result" aria-pressed={row.key === results.selected}
                onClick={() => results.pick(row.key)} disabled={busy}>
                <b>{row.title}</b><span className="figure">{row.currency}</span>
                <small>{row.detail}{row.conflict ? <> · <span className="warn-text">{row.conflict === "same_instrument_other_listing" ? "stesso ISIN in archivio" : "già in archivio"}</span></> : null}</small>
              </button>)}
            </div> : <p className="empty-state">{searched ? "Nessun risultato: puoi compilare i campi a mano." : "Cerca per vedere i listing; scegline uno per compilare la scheda."}</p>}
          </Card> : null}

          <fieldset className={`create-fields${blocking(conflict) ? " is-blocked" : ""}`} disabled={blocking(conflict)}>
            <legend className="sr-only">Campi della scheda</legend>
            {groups.map((group) => {
              const fields = group.fields.filter((field) => !field.fromDraft || draft);
              if (!fields.length) return null;
              return <Card key={group.title} title={group.title}>
                <div className={`form-grid${wideForm && fields.length > 4 ? " form-grid-3" : ""}`}>
                  {fields.map((field) => field.key === HOLDINGS_FIELD
                    ? <div key={field.key} className="field-stack sourced-field is-wide">
                      <div className="field-label-row"><span className="field-label">{field.label}</span></div>
                      <SegmentedControl small ariaLabel={field.label} value={form.holdings_download_policy}
                        options={HOLDINGS_OPTIONS} onChange={(value) => setValue(field, value)} />
                      <small>{form.holdings_download_policy === "enabled" ? "La composizione si scarica subito dopo la creazione e poi ogni trimestre."
                        : form.holdings_download_policy === "paused" ? "Niente download finché non lo riattivi dalla scheda."
                        : "Per un fondo che non la pubblica. Il CSV del gestore si può caricare comunque."}</small>
                    </div>
                    : <SourcedField key={field.key} field={field} value={valueOf(field)} source={sourceOf(field)}
                      onChange={(value) => setValue(field, value)} />)}
                </div>
              </Card>;
            })}
          </fieldset>
        </div>

        <div className="draft-bar" role="region" aria-label="Nuova scheda">
          <span role="status">{barText}</span>
          <div className="draft-bar-actions">
            <Link className="button" to={returnTo || "/instruments"}>Annulla</Link>
            <button type="button" className="button button-primary" onClick={() => void handleCreate()}
              disabled={busy || typeof prepared === "string" || blocking(conflict)}>Crea scheda</button>
          </div>
        </div>
      </section>
    </main>
  );
}
