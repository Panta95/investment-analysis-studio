import type { PriceRefreshReport } from "../../types/crypto";

/** L'esito di «Aggiorna prezzi» in una riga: cosa è arrivato e cosa no. */
export function summarizeRefresh(report: PriceRefreshReport): string {
  const series = report.assets.flatMap((asset) => asset.series.map((item) => ({ ...item, asset: asset.symbol })));
  const updated = series.filter((item) => item.status === "updated").length;
  const failed = series.filter((item) => item.status === "error");
  const parts = [
    updated ? `${updated} ${updated === 1 ? "serie aggiornata" : "serie aggiornate"}` : "serie già aggiornate",
    report.quotes.status === "updated" ? `${report.quotes.count} prezzi correnti` : report.quotes.status === "error" ? "prezzi correnti non arrivati" : null,
  ].filter(Boolean);
  const errors = failed.length
    ? ` Non riuscite: ${failed.map((item) => `${item.asset} (${item.provider === "yahoo" ? "Yahoo" : "CoinGecko"})`).join(", ")}; resta la cache.`
    : "";
  const fx = report.fx.status === "error" ? " Cambio dollaro non aggiornato." : "";
  return `Prezzi: ${parts.join(", ")}.${errors}${fx}`;
}
