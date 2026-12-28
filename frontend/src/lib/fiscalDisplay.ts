import type { FiscalEvent, FiscalSettlementDetail } from "../types/tax";

export function settlementLabel(s: FiscalSettlementDetail): string {
  if (s.status === "suspended") return "Addebito sospeso";
  if (s.inline) return "Inclusa nell’operazione";
  return s.status === "booked" ? "Addebito contabilizzato" : "Addebito previsto";
}

export function fiscalStatus(event: FiscalEvent): string {
  const labels = [...new Set((event.settlement_details ?? []).map(settlementLabel))];
  if (labels.length > 1) return "Stati diversi";
  if (labels.length) return labels[0];
  if (event.calculation_incomplete) return "Calcolo incompleto";
  return event.operative_tax > 0 ? "Stato addebito non disponibile" : "Nessuna imposta dovuta";
}

export function fiscalIncomplete(event: FiscalEvent): boolean {
  return !!event.calculation_incomplete || !!event.settlement_details?.some(s => s.status === "suspended");
}
