import { useState } from "react";
import { Link } from "react-router-dom";

import { useAuth } from "../../auth/AuthContext";
import Icon from "../../components/ui/Icon";
import { copyText } from "../../lib/clipboard";
import { formatInteger, plural } from "../../lib/format";
import { missingCards, type MissingCard } from "./model";
import type { BrokerImportState } from "./useBrokerImport";

/**
 * Gli ISIN della bozza ancora senza scheda, in un solo elenco: si copiano per
 * cercarli altrove o si crea la scheda, tornando qui. Creata la scheda, la
 * bozza si ricontrolla e l'ISIN esce dall'elenco.
 */
export default function MissingCardsCard({ state }: { state: BrokerImportState }) {
  const { preview, dirty } = state;
  const { isAdmin } = useAuth();
  const [copied, setCopied] = useState<{ key: string; ok: boolean } | null>(null);
  if (!preview) return null;
  const items = missingCards(preview.rows);
  if (!items.length) return null;
  const rows = items.reduce((sum, item) => sum + item.rows, 0);
  const returnTo = `/portfolios/real/${preview.portfolio_id}/imports?batch=${preview.id}`;
  const keyOf = (item: MissingCard) => `${item.isin}:${item.currency}`;

  async function copy(key: string, text: string) {
    setCopied({ key, ok: await copyText(text) });
  }
  const createLink = (item: MissingCard) => `/instruments/new?${new URLSearchParams({
    isin: item.isin, name: item.name, returnTo, ...(item.currency !== "EUR" ? { currency: item.currency } : {}),
  })}`;
  const all = [...new Set(items.map((item) => item.isin))];

  return <details className="card import-fold import-missing" open>
    <summary>Schede mancanti · {plural(all.length, "ISIN", "ISIN")} in {plural(rows, "riga", "righe")}</summary>
    <div className="import-fold-body">
      <p className="small muted">Queste righe restano «Da completare» finché non c’è una scheda dello strumento nella valuta del documento.
        {isAdmin ? dirty ? " Salva le modifiche alla bozza prima di creare una scheda." : " Creata la scheda, si torna qui." : " Chiedi all’amministratore di crearle, poi ricontrolla la bozza."}</p>
      <div className="import-missing-tools">
        <button type="button" className="button button-small" onClick={() => void copy("*", all.join("\n"))}>
          <Icon name={copied?.key === "*" && copied.ok ? "ok" : "file"} />{copied?.key === "*" && copied.ok ? "ISIN copiati" : "Copia tutti gli ISIN"}
        </button>
        {copied && !copied.ok ? <span className="small import-errors" role="alert">Copia non riuscita: seleziona il codice e copialo a mano.</span> : null}
      </div>
      <div className="table-wrap import-missing-list">
        <table className="data-table">
          <thead><tr><th>ISIN</th><th>Nel documento</th><th>Valuta</th><th className="num">Righe</th><th><span className="sr-only">Azioni</span></th></tr></thead>
          <tbody>{items.map((item) => {
            const key = keyOf(item);
            const done = copied?.key === key && copied.ok;
            return <tr key={key} data-isin={item.isin}>
              <td><code className="figure">{item.isin}</code></td>
              <td>{item.name || "—"}</td>
              <td>{item.currency}</td>
              <td className="num">{formatInteger(item.rows)}</td>
              <td className="import-missing-actions">
                <button type="button" className="button button-quiet button-small" aria-label={`Copia ${item.isin}`} onClick={() => void copy(key, item.isin)}>
                  <Icon name={done ? "ok" : "file"} />{done ? "Copiato" : "Copia"}
                </button>
                {isAdmin && !dirty ? <Link className="button button-small" to={createLink(item)}><Icon name="plus" />Crea la scheda</Link> : null}
              </td>
            </tr>;
          })}</tbody>
        </table>
      </div>
    </div>
  </details>;
}
