import { formatDate, formatNumber, formatPercent } from "../../lib/format";
import type { CouponSuggestion } from "../../types/wealth";
import { couponKey } from "./model";

interface Props {
  couponSuggestions: CouponSuggestion[];
  loading: boolean;
  ignoreCoupon: (suggestion: CouponSuggestion) => Promise<void>;
}

/** Cedole attese dal calendario della scheda e senza un movimento vicino.
 *
 *  E' un controllo, non una registrazione: l'importo vero lo porta la contabile.
 *  La stima del calendario sbaglia proprio sui titoli fuori norma (cedole
 *  cumulate, richiami, step-up, variabili, prima cedola irregolare), e una
 *  cedola registrata a stima andava poi corretta a mano quando arrivava il PDF. */
export default function CouponSuggestions({ couponSuggestions, loading, ignoreCoupon }: Props) {
  // Una striscia per cedola sopra il registro: è una cosa da fare, non una tabella da leggere.
  return (
    <div className="coupon-strips" role="region" aria-label="Cedole attese non trovate">
      {couponSuggestions.map((suggestion) => {
        const key = couponKey(suggestion);
        const frequency = suggestion.coupon_frequency === "semiannual" ? "semestrale" : suggestion.coupon_frequency === "quarterly" ? "trimestrale" : "annuale";
        return <div className="info-strip coupon-strip" key={key}>
          <span className="pill pill-measured pill-plain">Cedola attesa</span>
          <span><b>{suggestion.card_name ?? suggestion.card_id}</b> · {formatDate(suggestion.coupon_date)} · nominale {formatNumber(suggestion.quantity, 0)}
            {" "}· {formatPercent(suggestion.coupon_rate, 2)} {frequency}</span>
          <span className="coupon-strip-end">
            <button className="button button-small button-quiet" type="button" onClick={() => void ignoreCoupon(suggestion)} disabled={loading}
              title="Nasconde definitivamente questa cedola">Non l'ho ricevuta</button>
          </span>
        </div>;
      })}
      <p className="small muted">Date ricavate da scadenza e periodicità della scheda: nessuna cedola registrata vicino a queste date. Carica la contabile da <b>Importa Excel / PDF</b>, o registrala da <b>Nuova operazione</b> se l'intermediario non la fornisce. Se la cedola non c'è stata (titolo richiamato, cedola cumulata), premi «Non l'ho ricevuta».</p>
    </div>
  );
}
