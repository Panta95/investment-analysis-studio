import { Link, useLocation } from "react-router-dom";
import Caveat from "./Caveat";
import Icon from "./ui/Icon";

/**
 * Dopo la creazione di una scheda: l'esito dell'aggiornamento successivo, che
 * può fallire senza perdere la scheda, e, se richiesto, la scorciatoia per
 * crearne subito un'altra.
 */
export default function CreationNotice() {
  const { state } = useLocation();
  const notice = state?.creationNotice;
  const another = state?.createAnother === true;
  return <>
    {another ? <div className="status-banner creation-another" role="status">
      <span>Scheda creata.</span>
      <Link className="button button-small" to="/instruments/new"><Icon name="plus" />Crea un altro strumento</Link>
    </div> : null}
    {typeof notice === "string" && notice ? <Caveat kind="limit">{notice}</Caveat> : null}
  </>;
}
