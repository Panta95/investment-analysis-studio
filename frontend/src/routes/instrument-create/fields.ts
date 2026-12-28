import type { CategoryId } from "../../types/organization";
import type { InstrumentCardDraft } from "../../types/instrument";
import { PORTFOLIO_CATEGORIES } from "../../lib/organization";
import type { CreateMode } from "./model";

/** Da dove viene il valore di un campo; "manual" se l'hai scritto tu. */
export type FieldSource =
  | "morningstar" | "yahoo" | "borsaitaliana" | "mef" | "simpletools"
  | "suggested" | "search" | "manual";

export const SOURCE_LABELS: Record<FieldSource, string> = {
  morningstar: "Morningstar",
  yahoo: "Yahoo",
  borsaitaliana: "Borsa Italiana",
  mef: "MEF",
  simpletools: "simpletools",
  suggested: "suggerita",
  search: "dalla ricerca",
  manual: "a mano",
};

export interface FieldOption { value: string; label: string }

/**
 * Un campo del modulo. `need` dice cosa succede quando è vuoto:
 * - "expected": manca, in ambra, ed entra nell'elenco della barra in basso;
 * - "optional": facoltativo, neutro;
 * - "later": lo compila la fonte alla creazione (`note` dice quale).
 */
export interface FieldSpec {
  key: string;
  label: string;
  input?: "text" | "number" | "date" | "select";
  options?: FieldOption[];
  need?: "expected" | "optional" | "later";
  note?: string;
  wide?: boolean;
  readOnly?: boolean;
  step?: string;
  /** Il valore arriva dall'anagrafica letta e non si scrive qui. */
  fromDraft?: boolean;
}

interface FieldGroup { title: string; fields: FieldSpec[] }

/** I due campi che non stanno nel modulo del tipo ma nella pagina. */
export const CATEGORY_FIELD = "@category";
export const HOLDINGS_FIELD = "@holdings";

const CATEGORY_OPTIONS: FieldOption[] = [
  { value: "", label: "Nessuna (da classificare)" },
  ...PORTFOLIO_CATEGORIES.map((category) => ({ value: category.id, label: category.label })),
];

const category: FieldSpec = {
  key: CATEGORY_FIELD, label: "Categoria predefinita", input: "select", options: CATEGORY_OPTIONS,
  need: "expected", note: "Proposta quando aggiungi lo strumento a un portafoglio",
};

export const HOLDINGS_OPTIONS: FieldOption[] = [
  { value: "enabled", label: "Attivo" },
  { value: "paused", label: "In pausa" },
  { value: "not_applicable", label: "Non previsto" },
];

export const TYPE_OPTIONS: { value: CreateMode; label: string; hint: string; searchLabel: string; placeholder: string }[] = [
  {
    value: "isin", label: "ETF e fondi", searchLabel: "ISIN", placeholder: "Es. IE00B4L5Y983",
    hint: "Cerca per ISIN su Morningstar: trova il fondo su tutti i mercati in cui è quotato.",
  },
  {
    value: "stock", label: "Azioni", searchLabel: "Nome, ticker o ISIN", placeholder: "Es. Enel, ENEL.MI, IT0003128367",
    hint: "Cerca su Yahoo Finance per nome, ticker o ISIN. L'ISIN si ricava da Morningstar quando la ricerca non lo dà.",
  },
  {
    value: "bond", label: "Obbligazioni", searchLabel: "ISIN", placeholder: "Es. IT0005607970",
    hint: "Cerca per ISIN su Borsa Italiana; i titoli di Stato si completano con l'archivio del MEF, emissione e rimborso con simpletoolsforinvestors.",
  },
  {
    value: "certificate", label: "Certificati", searchLabel: "ISIN", placeholder: "Es. DE000VC1H8N4",
    hint: "Cerca per ISIN su Borsa Italiana (SeDeX e Cert-X). Il prezzo è in euro per pezzo, non per 100.",
  },
  {
    value: "unlisted", label: "Senza ISIN", searchLabel: "", placeholder: "",
    hint: "Per uno strumento che nessuna fonte conosce, come una polizza a gestione separata o un fondo non quotato. Si identifica per nome; i prezzi si calcolano dal rendimento fisso, se lo indichi, altrimenti li registri a mano.",
  },
  {
    value: "index", label: "Indici", searchLabel: "Nome o ticker", placeholder: "Es. S&P 500, ^GSPC",
    hint: "Cerca su Yahoo Finance. Un indice serve da benchmark e nelle analisi: non si compra e non ha fiscalità. Per confrontarlo con un ETF ad accumulazione preferisci la versione total return.",
  },
];

export const FIELD_GROUPS: Record<CreateMode, FieldGroup[]> = {
  isin: [
    { title: "Identità", fields: [
      { key: "name", label: "Nome", need: "expected", wide: true },
      { key: "isin", label: "ISIN", need: "expected" },
      { key: "canonical_symbol", label: "Ticker", need: "expected" },
      { key: "issuer", label: "Emittente", need: "expected" },
      { key: "domicile", label: "Domicilio", need: "expected" },
    ] },
    { title: "Quotazione", fields: [
      { key: "exchange", label: "Mercato", need: "expected" },
      { key: "currency", label: "Valuta", need: "expected" },
      { key: "quote_type", label: "Tipo", need: "expected" },
      { key: "morningstar_security_id", label: "ID Morningstar", readOnly: true, need: "optional", note: "Dal risultato scelto" },
    ] },
    { title: "Caratteristiche del fondo", fields: [
      { key: "asset_class", label: "Classe di attivo", need: "expected" },
      category,
      { key: "expense_ratio", label: "TER (% annuo)", input: "number", step: "0.001", need: "expected" },
      { key: "distribution_policy", label: "Distribuzione", need: "expected" },
    ] },
    { title: "Composizione e link", fields: [
      { key: HOLDINGS_FIELD, label: "Download della composizione", wide: true },
      { key: "issuer_url", label: "Pagina del gestore", need: "optional" },
      { key: "issuer_holdings_url", label: "File della composizione del gestore", need: "optional" },
    ] },
    { title: "Descrizione e note", fields: [
      { key: "description", label: "Descrizione", need: "optional", wide: true },
      { key: "notes", label: "Note", need: "optional", wide: true },
    ] },
  ],
  unlisted: [
    { title: "Identità", fields: [
      { key: "name", label: "Nome", need: "expected", wide: true },
      { key: "issuer", label: "Compagnia o gestore", need: "optional" },
      { key: "currency", label: "Valuta", need: "expected" },
      category,
    ] },
    { title: "Rendimento fisso", fields: [
      { key: "fixed_yield", label: "Rendimento (% annuo)", input: "number", step: "0.01", need: "optional",
        note: "Si consolida a ogni anniversario della decorrenza. Vuoto = prezzi a mano" },
      { key: "issue_date", label: "Decorrenza", input: "date", need: "optional", note: "Da qui parte il rendimento" },
      { key: "issue_price", label: "Valore iniziale della quota", input: "number", step: "0.0001", need: "optional",
        note: "1 se compri quote da 1 €" },
      { key: "maturity_date", label: "Scadenza", input: "date", need: "optional" },
    ] },
    { title: "Descrizione e note", fields: [
      { key: "description", label: "Descrizione", need: "optional", wide: true },
      { key: "notes", label: "Note", need: "optional", wide: true },
    ] },
  ],
  stock: [
    { title: "Identità", fields: [
      { key: "name", label: "Nome", need: "expected", wide: true },
      { key: "symbol", label: "Ticker Yahoo", need: "expected" },
      { key: "isin", label: "ISIN", need: "expected" },
    ] },
    { title: "Quotazione", fields: [
      { key: "exchange", label: "Mercato", need: "expected" },
      { key: "currency", label: "Valuta", need: "expected" },
      { key: "sector", label: "Settore", need: "later", note: "da Yahoo alla creazione" },
      { key: "country", label: "Paese", need: "later", note: "da Yahoo alla creazione" },
      category,
    ] },
    { title: "Descrizione", fields: [
      { key: "description", label: "Descrizione", need: "optional", wide: true },
    ] },
  ],
  bond: [
    { title: "Identità", fields: [
      { key: "name", label: "Nome", need: "expected", wide: true },
      { key: "isin", label: "ISIN", readOnly: true, need: "expected", note: "Quello cercato" },
      { key: "currency", label: "Valuta", need: "expected" },
      { key: "issuer", label: "Emittente", need: "expected" },
      { key: "issuer_type", label: "Tipo di emittente", input: "select", need: "expected", options: [
        { value: "", label: "Da scegliere" },
        { value: "government", label: "Stato (12,5 %)" },
        { value: "supranational", label: "Sovranazionale (12,5 %)" },
        { value: "corporate", label: "Società (26 %)" },
      ] },
      { key: "country", label: "Paese dell'emittente", need: "optional" },
      category,
    ] },
    { title: "Caratteristiche", fields: [
      { key: "coupon_rate", label: "Cedola annua (%)", input: "number", step: "0.01", need: "expected" },
      { key: "coupon_frequency", label: "Frequenza", input: "select", need: "expected", options: [
        { value: "", label: "Da scegliere" },
        { value: "annual", label: "Annuale" },
        { value: "semiannual", label: "Semestrale" },
        { value: "quarterly", label: "Trimestrale" },
      ] },
      { key: "maturity_date", label: "Scadenza", input: "date", need: "expected" },
      { key: "issue_date", label: "Emissione", input: "date", need: "expected" },
      { key: "issue_price", label: "Prezzo di emissione", input: "number", step: "0.001", need: "expected" },
      { key: "redemption_price", label: "Prezzo di rimborso", input: "number", step: "0.0001", need: "optional", note: "Vuoto: 100" },
      { key: "yahoo_symbol", label: "Ticker Yahoo", need: "optional", note: "Solo per i titoli quotati fuori dal MOT" },
    ] },
    { title: "Descrizione", fields: [
      { key: "description", label: "Descrizione", need: "optional", wide: true },
    ] },
  ],
  certificate: [
    { title: "Identità", fields: [
      { key: "name", label: "Nome", need: "expected", wide: true },
      { key: "isin", label: "ISIN", readOnly: true, need: "expected", note: "Quello cercato" },
      { key: "issuer", label: "Emittente", need: "expected" },
      { key: "currency", label: "Valuta", need: "expected" },
      { key: "listing_market", label: "Mercato", fromDraft: true, readOnly: true, need: "optional" },
      category,
    ] },
    { title: "Caratteristiche", fields: [
      { key: "underlying", label: "Sottostante", fromDraft: true, readOnly: true, need: "optional" },
      { key: "certificate_type", label: "Tipologia", fromDraft: true, readOnly: true, need: "optional" },
      { key: "capital_barrier_pct", label: "Barriera (%)", fromDraft: true, readOnly: true, need: "optional" },
      { key: "nominal_value", label: "Nominale", fromDraft: true, readOnly: true, need: "optional" },
      { key: "strike", label: "Strike", fromDraft: true, readOnly: true, need: "optional" },
      { key: "autocallable", label: "Autocallable", fromDraft: true, readOnly: true, need: "optional" },
      { key: "maturity_date", label: "Scadenza", input: "date", need: "expected" },
    ] },
    { title: "Descrizione", fields: [
      { key: "description", label: "Descrizione", need: "optional", wide: true },
    ] },
  ],
  index: [
    { title: "Identità", fields: [
      { key: "name", label: "Nome", need: "expected", wide: true },
      { key: "symbol", label: "Ticker Yahoo", need: "expected" },
      { key: "currency", label: "Valuta", need: "expected" },
      { key: "exchange", label: "Mercato", need: "optional" },
      { key: "total_return", label: "Tipo di rendimento", input: "select", need: "expected", options: [
        { value: "unknown", label: "Da scegliere (si deduce dal nome)" },
        { value: "false", label: "Prezzo" },
        { value: "true", label: "Total return (dividendi reinvestiti)" },
      ] },
      category,
    ] },
    { title: "Descrizione", fields: [
      { key: "description", label: "Descrizione", need: "optional", wide: true },
    ] },
  ],
};

/** Un campo vuoto: stringa vuota, oppure "unknown" del tipo di rendimento. */
export function isEmptyValue(value: string | null | undefined): boolean {
  return value == null || value.trim() === "" || value === "unknown";
}

const MARKETS: Record<string, string> = { SEDX: "SeDeX", ETLX: "Cert-X" };

/** I campi che vengono solo dall'anagrafica letta (certificati), come testo. */
export function draftValue(draft: InstrumentCardDraft | null, key: string): string {
  if (!draft) return "";
  const value = (draft as unknown as Record<string, unknown>)[key];
  if (value == null || value === "") return "";
  if (typeof value === "boolean") return value ? "Sì" : "No";
  if (key === "listing_market") return MARKETS[String(value)] ?? String(value);
  if (typeof value === "number") return String(value).replace(".", ",");
  return String(value);
}

/**
 * La categoria proposta prima che tu ne scelga una: dal tipo e, per fondi e
 * indici, dalla classe di attivo o dal nome. Nulla se non si capisce.
 */
export function suggestCategory(mode: CreateMode, text: string): CategoryId | "" {
  if (mode === "bond") return "bonds";
  if (mode === "stock") return "equity";
  if (mode === "certificate") return "certificates";
  const value = text.toLowerCase();
  // Prima delle altre: «Equity Allocation» è un misto, non un azionario.
  if (/allocation|bilanciat|multi[- ]?asset|lifestrategy|target date/.test(value)) return "balanced";
  if (/obblig|bond|fixed income|treasury|govt|aggregate/.test(value)) return "bonds";
  if (/monetar|money market|liquidit/.test(value)) return "cash";
  if (/\boro\b|gold|commodit|materie prime|silver|argento/.test(value)) return "commodities";
  if (/azion|equity|stock|msci|s&p|stoxx|nasdaq|ftse|dax|nikkei|russell/.test(value)) return "equity";
  return "";
}

/** Le etichette dei campi attesi che mancano, per la barra in basso. */
export function missingLabels(groups: FieldGroup[], valueOf: (field: FieldSpec) => string): string[] {
  return groups.flatMap((group) => group.fields)
    .filter((field) => field.need === "expected" && isEmptyValue(valueOf(field)))
    .map((field) => {
      const label = field.label.replace(/ \(.*\)$/, "");
      // "Nome" → "nome", ma "ISIN" e "TER" restano sigle.
      return /^[A-Z][a-zà-ù]/.test(label) ? label[0].toLowerCase() + label.slice(1) : label;
    });
}
