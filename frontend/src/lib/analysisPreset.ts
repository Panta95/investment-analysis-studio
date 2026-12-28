import { isoDateDaysAgo } from "./dates";
import type {
  AnalysisCurrencyMode,
  AnalysisInstrumentInput,
  MaxStartStrategy,
  ProviderLiteral,
  RollingWindowPosition,
  RollingWindowUnit
} from "../types/market";
import type { ServerWatchlist } from "../types/watchlist";

/**
 * Serializzazione delle configurazioni di analisi salvate.
 *
 * Sta qui e non nella pagina perché è l'unica parte del salvataggio che si possa
 * sbagliare in silenzio: il backend accetta un `payload` JSON qualunque e non
 * verifica nulla (per scelta — non deve sapere cosa contiene una configurazione),
 * quindi se questa lettura scarta un campo nessuno se ne accorge finché non si
 * ricarica un preset e manca qualcosa. Volerla testabile è il motivo del modulo.
 */

/** Versione del payload salvato: la 1 non aveva portafogli, valuta né serie spente. */
const ANALYSIS_PRESET_VERSION = 2;

export type InstrumentSource = "manual" | "search" | "card";

export interface AnalysisInstrument extends AnalysisInstrumentInput {
  id: string;
  displayName: string;
  source: InstrumentSource;
  cardId?: string | null;
  secondary?: string | null;
  /** Il listing Morningstar scelto (indice nei risultati di ricerca): senza,
   *  l'aggiornamento prezzi scarica il primo listing qualunque cosa si sia
   *  scelto. Per le schede salvate non serve: il backend risolve il securityID. */
  itemRange?: number;
  /** Il nome breve della voce nella barra del confronto: il ticker della scheda. */
  label?: string | null;
}

/** Una configurazione di analisi salvata: non più solo un elenco di simboli, ma
 *  tutto ciò che serve a ritrovare la stessa schermata — portafogli e modelli
 *  inclusi, valuta di misura inclusa (cambia ogni numero: un preset che non la
 *  ricorda non è un preset) e serie spente incluse. */
export interface AnalysisPreset {
  id: string;
  name: string;
  instruments: AnalysisInstrument[];
  portfolioIds: string[];
  /** I portafogli di cui mostrare anche le singole posizioni (sottoinsieme di
   *  `portfolioIds`). */
  componentPortfolioIds: string[];
  startDate: string;
  endDate: string;
  selectedPeriodPreset: string;
  maxRangeStrategy: MaxStartStrategy;
  rollingWindowValue: number;
  rollingWindowUnit: RollingWindowUnit;
  rollingWindowPosition: RollingWindowPosition;
  currencyMode: AnalysisCurrencyMode;
  /** Le serie disattivate, per chiave di analisi. */
  hiddenKeys: string[];
  /** Solo nella bozza della sessione: il nome dell'analisi salvata da cui viene. */
  savedName?: string | null;
}

export function presetPayload(preset: AnalysisPreset): Record<string, unknown> {
  return {
    // I payload della versione 1 non hanno questo campo e restano leggibili:
    // presetFromStored dà un default a tutto ciò che manca.
    version: ANALYSIS_PRESET_VERSION,
    instruments: preset.instruments,
    portfolioIds: preset.portfolioIds,
    componentPortfolioIds: preset.componentPortfolioIds,
    startDate: preset.startDate,
    endDate: preset.endDate,
    selectedPeriodPreset: preset.selectedPeriodPreset,
    maxRangeStrategy: preset.maxRangeStrategy,
    rollingWindowValue: preset.rollingWindowValue,
    rollingWindowUnit: preset.rollingWindowUnit,
    rollingWindowPosition: preset.rollingWindowPosition,
    currencyMode: preset.currencyMode,
    hiddenKeys: preset.hiddenKeys
  };
}

export function presetFromServer(item: ServerWatchlist): AnalysisPreset | null {
  return presetFromStored({
    ...item.payload,
    id: item.id,
    name: item.name
  });
}

export function presetFromStored(value: unknown, allowEmpty = false): AnalysisPreset | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  const name = String(record.name ?? "").trim();
  if (!name) return null;

  const instruments = Array.isArray(record.instruments)
    ? record.instruments
        .map(instrumentFromStored)
        .filter((item): item is AnalysisInstrument => item !== null)
    : Array.isArray(record.symbols)
      ? record.symbols
          .map((symbol) => String(symbol ?? "").trim())
          .filter(Boolean)
          .map((symbol) =>
            createInstrument({
              provider: isProvider(record.provider)
                ? record.provider
                : providerForIdentifier(symbol),
              symbol,
              displayName: normalizeSymbol(symbol),
              source: "manual"
            })
          )
      : [];

  const portfolioIds = Array.isArray(record.portfolioIds)
    ? record.portfolioIds.map((item) => String(item ?? "").trim()).filter(Boolean)
    : [];
  // Espandere un portafoglio che non è più selezionato non vuol dire niente: si
  // filtra qui invece di lasciare che la richiesta porti un id orfano.
  const componentPortfolioIds = Array.isArray(record.componentPortfolioIds)
    ? record.componentPortfolioIds
        .map((item) => String(item ?? "").trim())
        .filter((item) => portfolioIds.includes(item))
    : [];

  // Un preset fatto di soli modelli è legittimo: prima si pretendevano strumenti,
  // e un set del genere veniva scartato in silenzio al ricaricamento.
  if (!allowEmpty && !instruments.length && !portfolioIds.length) return null;

  return {
    id: String(record.id ?? Date.now()),
    name,
    instruments,
    portfolioIds,
    componentPortfolioIds,
    startDate: String(record.startDate ?? isoDateDaysAgo(365 * 5)),
    endDate: String(record.endDate ?? isoDateDaysAgo(0)),
    selectedPeriodPreset: String(record.selectedPeriodPreset ?? "custom"),
    maxRangeStrategy: record.maxRangeStrategy === "oldest" ? "oldest" : "newest",
    rollingWindowValue: Number(record.rollingWindowValue ?? 6),
    rollingWindowUnit: isRollingUnit(record.rollingWindowUnit) ? record.rollingWindowUnit : "month",
    rollingWindowPosition: isRollingPosition(record.rollingWindowPosition)
      ? record.rollingWindowPosition
      : "end",
    currencyMode: record.currencyMode === "native" ? "native" : "eur",
    hiddenKeys: Array.isArray(record.hiddenKeys)
      ? record.hiddenKeys.map((item) => String(item ?? "")).filter(Boolean)
      : [],
    ...(typeof record.savedName === "string" && record.savedName ? { savedName: record.savedName } : {})
  };
}

function instrumentFromStored(value: unknown): AnalysisInstrument | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  if (!isProvider(record.provider)) return null;
  const symbol = String(record.symbol ?? "").trim();
  if (!symbol) return null;
  const source = isInstrumentSource(record.source) ? record.source : "manual";
  // itemRange va conservato: è il listing Morningstar scelto dall'utente. Senza,
  // dopo un salva/ricarica "Aggiorna prezzi" riscaricava il primo listing qualunque
  // cosa si fosse scelto — altra borsa, altra valuta, altri prezzi.
  const itemRange = Number(record.itemRange);
  // Le analisi salvate prima della leva non hanno il campo: valgono 1×.
  const leverage = normalizeLeverage(record.leverage);
  return createInstrument({
    provider: record.provider,
    symbol,
    displayName: String(record.displayName ?? symbol),
    source,
    cardId: record.cardId == null ? null : String(record.cardId),
    secondary: record.secondary == null ? null : String(record.secondary),
    itemRange: Number.isFinite(itemRange) && itemRange >= 0 ? itemRange : undefined,
    leverage: leverage ?? undefined,
    ...(typeof record.label === "string" && record.label ? { label: record.label } : {})
  });
}

export function createInstrument(input: Omit<AnalysisInstrument, "id">): AnalysisInstrument {
  const symbol = normalizeSymbol(input.symbol);
  const { leverage, ...rest } = input;
  const factor = leverage ?? 1;
  // Lo stesso strumento a leve diverse sono due voci: la leva entra nell'id, ma
  // solo se diversa da 1, così id e preset senza leva restano quelli di prima.
  return {
    ...rest,
    ...(factor !== 1 ? { leverage: factor } : {}),
    symbol,
    displayName: input.displayName?.trim() || symbol,
    id: `${input.provider}:${symbol.toUpperCase()}${factor !== 1 ? `@${factor}x` : ""}`
  };
}

export const MAX_LEVERAGE = 10;

/** La leva di una voce: 1 quando non è indicata. */
export function instrumentLeverage(instrument: { leverage?: number }): number {
  return instrument.leverage ?? 1;
}

/** Una leva valida, in (0, MAX_LEVERAGE], o null. */
export function normalizeLeverage(value: unknown): number | null {
  if (value == null || value === "") return null;
  const leverage = Number(value);
  return Number.isFinite(leverage) && leverage > 0 && leverage <= MAX_LEVERAGE ? leverage : null;
}

/** "2×", "1,5×": la stessa forma breve del backend, con la virgola italiana. */
export function leverageText(leverage: number): string {
  return `${String(leverage).replace(".", ",")}×`;
}

export function providerForIdentifier(value: string): ProviderLiteral {
  return isIsin(value) ? "morningstar" : "yahoo";
}

export function isIsin(value: string) {
  const cleaned = value.trim().replace(/\s/g, "").toUpperCase();
  return /^[A-Z]{2}[A-Z0-9]{9}\d$/.test(cleaned);
}

export function normalizeSymbol(value: string) {
  return value.trim().replace(/\s+/g, "").toUpperCase();
}

function isProvider(value: unknown): value is ProviderLiteral {
  return value === "yahoo" || value === "morningstar" || value === "borsaitaliana";
}

function isRollingUnit(value: unknown): value is RollingWindowUnit {
  return value === "day" || value === "month" || value === "year";
}

function isRollingPosition(value: unknown): value is RollingWindowPosition {
  return value === "start" || value === "end";
}

function isInstrumentSource(value: unknown): value is InstrumentSource {
  return value === "manual" || value === "search" || value === "card";
}
