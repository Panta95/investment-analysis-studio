import { MISSING, formatDate, formatDateTime, formatNumber, formatTime } from "../../lib/format";
import type { AccountType, Compartment, CryptoKind, Custody, EvmNetworkId, ExchangeId, Family } from "../../types/crypto";

export const KIND_LABELS: Record<CryptoKind, string> = {
  coin: "moneta",
  token: "token",
  liquid_staking: "liquid staking",
  stablecoin: "stablecoin",
  fiat: "valuta",
};

export const COMPARTMENT_LABELS: Record<Compartment, string> = {
  available: "disponibile",
  staked: "in staking",
  unbonding: "in sblocco",
  rewards: "ricompense",
  earn: "interessi flessibili",
  locked: "vincolato",
};

/** I comparti che una venue manuale propone: gli altri arrivano con i lettori. */
export const MANUAL_COMPARTMENTS: Compartment[] = ["available", "earn", "locked"];

export const EXCHANGE_LABELS: Record<ExchangeId, string> = {
  bybit_eu: "Bybit EU",
  okx_eea: "OKX EEA",
};

/** Da dove si crea la chiave: le entità europee, le sole provate. */
export const EXCHANGE_HINTS: Record<ExchangeId, string> = {
  bybit_eu: "bybit.eu → profilo → API → Crea nuova chiave → chiavi generate dal sistema → «Sola lettura», senza IP. Scade dopo circa 90 giorni.",
  okx_eea: "my.okx.com → profilo → API → Crea chiave API V5 → «Trading API», solo il permesso «Leggi», senza IP. La passphrase la scegli tu.",
};

/** I conti di un exchange da cui vengono i saldi. */
export const ACCOUNT_LABELS: Record<string, string> = {
  unified: "unificato", spot: "spot", funding: "Funding", trading: "trading", earn: "Earn", staking: "staking"
};

export const CUSTODY_LABELS: Record<Custody, string> = {
  self: "Autocustodia",
  platform: "Exchange e piattaforme",
};

/** Decimali mostrati di una quantità: l'esatto resta nel titolo della cella. */
const SHOWN_DECIMALS = 8;

/**
 * Una quantità esatta (testo decimale col punto) scritta all'italiana, con le
 * migliaia separate. Oltre gli otto decimali si tronca: la cifra intera si
 * legge passando sopra.
 */
export function formatQuantity(value: string | null | undefined): string {
  if (value == null || value === "") return MISSING;
  const negative = value.startsWith("-");
  const [integer, decimals = ""] = value.replace("-", "").split(".");
  const grouped = integer.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  const shown = decimals.slice(0, SHOWN_DECIMALS).replace(/0+$/, "");
  // Un residuo negativo sotto l'ottavo decimale si legge «0», non «−0».
  const zero = /^0*$/.test(integer) && !shown;
  return `${negative && !zero ? "−" : ""}${grouped}${shown ? `,${shown}` : ""}`;
}

/** Un prezzo in dollari: quattro decimali sotto l'unità, due sopra. */
export function formatUsd(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return MISSING;
  return `${formatNumber(value, Math.abs(value) >= 1 ? 2 : 4)} $`;
}

/** Un prezzo in euro con la stessa regola dei decimali. */
export function formatEurPrice(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return MISSING;
  return `${formatNumber(value, Math.abs(value) >= 1 ? 2 : 4)} €`;
}

const SOURCE_LABELS: Record<string, string> = {
  yahoo: "chiusura Yahoo",
  coingecko: "chiusura CoinGecko",
  coingecko_current: "CoinGecko",
  manual: "CSV",
  fiat: "valuta",
};

/** «CoinGecko, 08:00» o «chiusura Yahoo del 10/11»: fonte ed età del prezzo. */
export function priceAge(source: string | null, at: string | null): string {
  if (!source) return "nessuna fonte";
  if (source === "fiat") return "valuta";
  const label = SOURCE_LABELS[source] ?? source;
  if (!at) return label;
  if (source === "coingecko_current") {
    const sameDay = new Date(at).toDateString() === new Date().toDateString();
    return sameDay ? `${label}, ${formatTime(at)}` : `${label}, ${formatDateTime(at)}`;
  }
  return `${label} del ${formatDate(at.slice(0, 10)).slice(0, 5)}`;
}

export const NETWORK_LABELS: Record<string, string> = {
  bitcoin: "Bitcoin",
  ethereum: "Ethereum",
  base: "Base",
  optimism: "Optimism",
  arbitrum: "Arbitrum",
  bsc: "BNB Chain",
  cronos: "Cronos",
  solana: "Solana",
  cosmoshub: "Cosmos Hub",
  osmosis: "Osmosis",
  cryptoorgchain: "Crypto.org",
};

/** Le reti EVM nell'ordine del backend (services/crypto/networks.py). */
export const EVM_NETWORKS: EvmNetworkId[] = ["ethereum", "base", "optimism", "arbitrum", "bsc", "cronos"];

export const FAMILY_LABELS: Record<Family, string> = {
  bitcoin: "Bitcoin",
  evm: "EVM",
  solana: "Solana",
  cosmos: "Cosmos",
};

/** Le catene Cosmos lette, dal prefisso dell'indirizzo (services/crypto/networks.py). */
const COSMOS_PREFIXES: Record<string, string> = {
  cosmos: "cosmoshub",
  osmo: "osmosis",
  cro: "cryptoorgchain",
};

/** La catena Cosmos di un indirizzo, dal prefisso; null se non è di una catena letta. */
export function cosmosChainOf(value: string): string | null {
  const text = value.trim().toLowerCase();
  const separator = text.lastIndexOf("1");
  if (separator <= 0 || text.length < 39) return null;
  return COSMOS_PREFIXES[text.slice(0, separator)] ?? null;
}

export const ACCOUNT_TYPE_LABELS: Record<AccountType, string> = {
  native: "Native SegWit · BIP84",
  taproot: "Taproot · BIP86",
  segwit: "SegWit · BIP49",
  legacy: "Legacy · BIP44",
};

/** «0x3f2a…9c41»: un indirizzo lungo, riconoscibile in poco spazio. */
export function shortAddress(value: string | null | undefined): string {
  if (!value) return MISSING;
  return value.length > 16 ? `${value.slice(0, 6)}…${value.slice(-4)}` : value;
}

/** Satoshi in BTC, testo decimale esatto. */
export function satoshiToBtc(satoshi: number): string {
  const whole = Math.trunc(satoshi / 1e8);
  const rest = String(satoshi % 1e8).padStart(8, "0").replace(/0+$/, "");
  return rest ? `${whole}.${rest}` : String(whole);
}

/** Un blocco con le migliaia separate: 975.812. */
export function formatBlock(block: string | null | undefined): string {
  return block ? block.replace(/\B(?=(\d{3})+(?!\d))/g, ".") : MISSING;
}
