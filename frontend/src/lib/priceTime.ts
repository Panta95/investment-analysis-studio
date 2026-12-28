import { formatDate, formatTime } from "./format";
import { todayIsoDate } from "./dates";
import type { PositionPerformance, PriceKind, PricesAsOf, PriceSourceCount } from "../types/wealth";

/** Il nome breve di una fonte di prezzi, per chi legge. */
export function providerName(provider: string | null | undefined): string {
  if (!provider) return "";
  const names: Record<string, string> = {
    morningstar: "Morningstar",
    yahoo: "Yahoo",
    borsaitaliana: "Borsa Italiana",
    manual: "manuale",
    computed: "rendimento fisso",
  };
  return names[provider] ?? provider;
}

/**
 * Che prezzo è e da dove viene, senza la data: "NAV Morningstar", "chiusura
 * Yahoo", "Yahoo in tempo reale", "quotazione Yahoo", "prezzo manuale".
 * Il NAV di un fondo e il prezzo di borsa di un ETF sono due numeri diversi:
 * per questo il tipo viene prima della fonte.
 */
export function priceSourceLabel(
  kind: PriceKind | null | undefined,
  provider: string | null | undefined,
  isLive = false,
): string {
  const name = providerName(provider);
  if (kind === "manual" || provider === "manual") return "prezzo manuale";
  if (provider === "computed") return "valore calcolato dal rendimento fisso";
  if (kind === "quote") return isLive ? `${name} in tempo reale` : `quotazione ${name}`;
  if (kind === "nav") return `NAV ${name}`;
  if (kind === "close") return `chiusura ${name}`;
  return name;
}

/** "17/07" quest'anno, "17/07/2025" se è di un altro anno. */
function dayLabel(iso: string): string {
  const full = formatDate(iso);
  return iso.slice(0, 4) === todayIsoDate().slice(0, 4) ? full.slice(0, 5) : full;
}

/**
 * Di quando e' il prezzo di una posizione, per esteso: data, ora se è una
 * quotazione, tipo e fonte. Una quotazione di adesso porta l'ora dello
 * scambio; se il provider non la dice, l'ora in cui e' stata letta, chiamata
 * cosi'. Una chiusura o un NAV hanno solo la data: i provider non danno l'ora.
 */
export function positionPriceLabel(position: PositionPerformance): string {
  if (!position.price_date) return "";
  const day = formatDate(position.price_date);
  const source = priceSourceLabel(position.price_kind, position.price_provider, position.price_is_live);
  if (!position.price_is_live) return source ? `${day} · ${source}` : day;
  const live = source || "in tempo reale";
  if (position.price_quoted_at) return `${day} ${formatTime(position.price_quoted_at)} · ${live}`;
  if (position.price_fetched_at) {
    return `${day} · ${live}, letto alle ${formatTime(position.price_fetched_at)}`;
  }
  return `${day} · ${live}`;
}

/**
 * La provenienza del prezzo in una riga corta, per la tabella delle posizioni:
 * "05/11 NAV Morningstar", "15:42 Yahoo tempo reale", "fermo al 17/07 Yahoo".
 * Di oggi basta l'ora; per un prezzo rimasto indietro conta da quando.
 */
export function positionPriceLine(position: PositionPerformance): string {
  if (!position.price_date) return "";
  const day = dayLabel(position.price_date);
  const name = providerName(position.price_provider);
  if (position.price_lag_days) return `fermo al ${day}${name ? ` ${name}` : ""}`;
  if (position.price_is_live) {
    const moment = position.price_quoted_at ?? position.price_fetched_at;
    const when = moment ? formatTime(moment) : "oggi";
    return `${when}${name ? ` ${name}` : ""} tempo reale`;
  }
  const source = priceSourceLabel(position.price_kind, position.price_provider);
  return source ? `${day} ${source}` : day;
}

/** "oggi alle 19:05", "ieri alle 19:05", "il 03/11 alle 19:05". */
export function checkedLabel(moment: string | null | undefined): string {
  if (!moment) return "";
  const date = new Date(moment);
  if (Number.isNaN(date.getTime())) return "";
  const local = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
  const today = todayIsoDate();
  const yesterday = new Date(`${today}T12:00:00`);
  yesterday.setDate(yesterday.getDate() - 1);
  const yesterdayIso = `${yesterday.getFullYear()}-${String(yesterday.getMonth() + 1).padStart(2, "0")}-${String(yesterday.getDate()).padStart(2, "0")}`;
  const time = formatTime(moment);
  if (local === today) return `oggi alle ${time}`;
  if (local === yesterdayIso) return `ieri alle ${time}`;
  return `il ${dayLabel(local)} alle ${time}`;
}

interface PriceStatusRow {
  label: string;
  value: string;
  /** "warn" quando la riga segnala qualcosa da aggiornare. */
  tone?: "warn";
  /** Le schede di cui parla la riga, da aprire. */
  links?: { label: string; to: string }[];
}

function sourcesText(sources: PriceSourceCount[]): string {
  return sources
    .map((item) => `${item.count} ${priceSourceLabel(item.kind, item.provider, item.is_live)}`)
    .join(" · ");
}

/**
 * A che prezzi e' valorizzato il totale, riga per riga: quando, di che tipo,
 * da quali fonti, quando sono state controllate, con quali cambi, e cosa resta
 * indietro. Le ultime righe compaiono solo quando c'e' qualcosa da dire.
 */
export function priceStatusRows(asOf: PricesAsOf): PriceStatusRow[] {
  const latest = formatDate(asOf.latest_date);
  const oldest = formatDate(asOf.oldest_date);
  const rows: PriceStatusRow[] = [];
  if (!asOf.live_count) {
    rows.push({ label: "Prezzi", value: `chiusura del ${latest}` });
    if (asOf.oldest_date < asOf.latest_date) {
      rows.push({ label: "Tipo", value: `${asOf.close_count} chiusure, dal ${oldest}` });
    } else {
      rows.push({ label: "Tipo", value: `${asOf.close_count} chiusure` });
    }
  } else {
    const time = asOf.latest_time
      ? asOf.latest_is_read_time
        ? `, letti alle ${formatTime(asOf.latest_time)}`
        : ` ${formatTime(asOf.latest_time)}`
      : "";
    rows.push({ label: "Prezzi", value: `${latest}${time}` });
    const closes = asOf.close_count
      ? ` · ${asOf.close_count} alla chiusura${asOf.oldest_date < asOf.latest_date ? ` (dal ${oldest})` : ""}`
      : "";
    rows.push({ label: "Tipo", value: `${asOf.live_count} in tempo reale${closes}` });
  }
  if (asOf.sources?.length) rows.push({ label: "Fonti", value: sourcesText(asOf.sources) });
  if (asOf.checked_at) {
    const oldestChecked = asOf.oldest_checked_at && asOf.oldest_checked_at.slice(0, 10) < asOf.checked_at.slice(0, 10)
      ? ` · il più vecchio ${checkedLabel(asOf.oldest_checked_at)}`
      : "";
    rows.push({ label: "Controllati", value: `${checkedLabel(asOf.checked_at)}${oldestChecked}` });
  }
  const fx = Object.entries(asOf.fx_dates ?? {});
  if (fx.length) {
    rows.push({
      label: "Cambi",
      value: fx.map(([currency, day]) => `${currency} ${formatDate(day)}`).join(" · "),
    });
  }
  if (asOf.lagging_count) {
    const lagging = asOf.lagging ?? [];
    rows.push({
      label: "Fermi",
      value: lagging.length
        ? lagging.map((item) => `${item.name ?? item.card_id} al ${dayLabel(item.price_date)}`).join(" · ")
        : `${asOf.lagging_count} ${asOf.lagging_count === 1 ? "posizione" : "posizioni"} con il prezzo indietro rispetto alle altre`,
      tone: "warn",
      ...(lagging.length ? {
        links: lagging.map((item) => ({
          label: `${item.name ?? item.card_id} al ${dayLabel(item.price_date)}`,
          to: `/instruments/${encodeURIComponent(item.card_id)}?view=prices`,
        })),
      } : {}),
    });
  }
  if (asOf.holdings_stale_count) {
    rows.push({
      label: "Sottostanti",
      value: `${asOf.holdings_stale_count} ${asOf.holdings_stale_count === 1 ? "fondo" : "fondi"} con la composizione da aggiornare`,
      tone: "warn",
    });
  }
  return rows;
}
