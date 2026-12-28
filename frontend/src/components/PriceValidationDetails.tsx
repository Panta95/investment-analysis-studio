import type { PriceValidationDetails as Details } from "../types/priceValidation";

const reasons: Record<string, string> = {
  invalid_number: "valore numerico non valido", missing_price: "prezzo obbligatorio mancante",
  invalid_date: "data non valida", invalid_row: "osservazione malformata",
  conflicting_duplicate: "valori discordanti per la stessa data", identity_mismatch: "identità o valuta inattesa",
  invalid_identity: "identificativo non valido", invalid_currency: "unità monetaria non valida",
  missing_currency: "valuta non disponibile", basis_change: "cambio della base della serie non consentito",
};

export function PriceValidationDetails({ data }: { data?: Details | null }) {
  if (!data) return null;
  return <>
    {Boolean(data.rows_received) && <p className="compact-meta">
      Ricevute {data.rows_received} · utilizzabili {data.rows_usable ?? 0} · invalide {data.rows_invalid ?? 0}
      {Boolean(data.rows_skipped) && ` · saltate per prezzi mancanti ${data.rows_skipped}`}
      {Boolean(data.rows_duplicate) && ` · duplicate ${data.rows_duplicate}`}
      {Boolean(data.rows_excluded) && ` · escluse dal contratto ${data.rows_excluded}`}
    </p>}
    {data.price_basis === "nav" && <p className="compact-meta">Serie NAV: non comprende una serie total return.</p>}
    {data.warnings?.map((warning, i) => <p className="status-note" key={`warning-${i}`}>Avviso: {warning}</p>)}
    {data.issues?.map((issue, i) => <p className="compact-meta" key={`issue-${i}`}>
      {issue.provider} {issue.symbol} · {issue.field}{issue.date && ` · ${issue.date}`}: {reasons[issue.code] ?? "dato non valido"}.
    </p>)}
    {(data.issue_count ?? 0) > (data.issues?.length ?? 0) && <p className="compact-meta">Ulteriori problemi: {(data.issue_count ?? 0) - (data.issues?.length ?? 0)}.</p>}
  </>;
}
