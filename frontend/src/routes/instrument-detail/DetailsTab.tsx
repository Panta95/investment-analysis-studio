import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { listInstrumentCards, searchInstrumentCards } from "../../api/instruments";
import InstrumentFacts, { sourceLabel } from "../../components/InstrumentFacts";
import Icon from "../../components/ui/Icon";
import { Card } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import { errorMessage, formatDate } from "../../lib/format";
import type { InstrumentCardDetail, InstrumentCardSummary, InstrumentSearchResult } from "../../types/instrument";

interface ListingRow {
  key: string;
  market: string;
  ticker: string;
  currency: string;
  card: InstrumentCardSummary | null;
}

/** Il listing della fonte corrisponde a una scheda in archivio? Prima l'ID Morningstar, poi ticker e valuta. */
function matches(result: InstrumentSearchResult, card: InstrumentCardSummary) {
  if (result.morningstar_security_id && card.morningstar_security_id) return result.morningstar_security_id === card.morningstar_security_id;
  const symbol = result.symbol?.toUpperCase();
  if (!symbol || result.currency !== card.currency) return false;
  return [card.canonical_symbol, card.yahoo_symbol?.split(".")[0]].some((value) => value?.toUpperCase() === symbol);
}

const inUse = (card: InstrumentCardSummary) => Boolean(card.usage?.uses.some((use) => !["history", "replacement", "note"].includes(use.kind)));

/**
 * L'anagrafica condivisa in sola lettura, con "Rileggi" e Modifica nel pannello
 * laterale; descrizione, note e link; gli altri listing dello stesso ISIN letti
 * dalla fonte, con la sostituzione nei tuoi utilizzi; archivia ed elimina in fondo.
 */
export default function DetailsTab({ card, isAdmin, busy, onEdit, onReread, onReplace, onArchive, onDelete }: {
  card: InstrumentCardDetail;
  isAdmin: boolean;
  busy: boolean;
  onEdit: () => void;
  onReread: () => void;
  onReplace: (targetId?: string) => void;
  onArchive: () => void;
  onDelete: () => void;
}) {
  const listings = Boolean(card.isin) && !["bond", "certificate", "index"].includes(card.instrument_type);
  const source = sourceLabel(card.provider_source);
  const usage = card.usage;
  const archived = card.status === "archived";
  return <div className="instrument-details">
    <Card title="Anagrafica" className="details-card" aside={<>
      <span>condivisa{source ? ` · da ${source}` : ""}, aggiornata il {formatDate(String(card.updated_at).slice(0, 10))}</span>
      {isAdmin ? <>
        <button type="button" className="button button-small button-quiet" disabled={busy} onClick={onReread}><Icon name="refresh" />Rileggi</button>
        <button type="button" className="button button-small" onClick={onEdit}><Icon name="edit" />Modifica</button>
      </> : null}
    </>}>
      <InstrumentFacts card={card} />
    </Card>

    <div className="grid-2">
      <Card title="Descrizione e note condivise" aside={<span>le vedono tutti gli utenti</span>}>
        {card.description ? <p className="details-text">{card.description}</p> : <p className="small muted">Nessuna descrizione.</p>}
        <p className="small muted">{card.notes ? `Note: ${card.notes}` : "Nessuna nota condivisa."}</p>
      </Card>
      <Card title="Link" aside={<span>{card.links.length}</span>}>
        {card.links.length ? <div className="link-list">{card.links.map((link) =>
          <a key={link.id} href={link.url} target="_blank" rel="noreferrer">
            <Icon name="external" /><span><strong>{link.label}</strong> <span className="muted small">· {link.link_type}</span></span>
            <span className="muted small">{link.format}</span>
          </a>)}</div> : <p className="small muted">Nessun link salvato.</p>}
      </Card>
    </div>

    {listings ? <ListingsCard card={card} isAdmin={isAdmin} onReplace={onReplace} /> : null}

    {isAdmin ? <section className="card danger-zone details-danger">
      <div>
        <h2>Archivia o elimina</h2>
        <p>{archived
          ? "La scheda è archiviata: non compare nell'elenco né nelle ricerche, ma portafogli, modelli e analisi continuano a usarla."
          : "Archiviata, la scheda sparisce dall'elenco e dalle ricerche ma portafogli, modelli e analisi continuano a usarla."}
          {" "}Eliminare è possibile solo quando nessun utilizzo la blocca.
          {usage ? usage.uses.length ? ` Oggi: ${usage.summary.toLowerCase()}${usage.can_delete ? ", nessuno la blocca" : ""}.`
            : " Oggi non la usa nessuno." : ""}</p>
      </div>
      <div className="danger-actions">
        <button type="button" className="button" disabled={busy} onClick={onArchive}>{archived ? "Ripristina" : "Archivia"}</button>
        <button type="button" className="button button-danger" disabled={busy || (usage ? !usage.can_delete : false)} onClick={onDelete}>Elimina</button>
      </div>
    </section> : null}
  </div>;
}

function ListingsCard({ card, isAdmin, onReplace }: {
  card: InstrumentCardDetail;
  isAdmin: boolean;
  onReplace: (targetId?: string) => void;
}) {
  const [rows, setRows] = useState<ListingRow[] | null>(null);
  const [sourceError, setSourceError] = useState("");

  useEffect(() => {
    let current = true;
    const isin = card.isin!;
    setRows(null); setSourceError("");
    Promise.all([
      listInstrumentCards({ query: isin, limit: 200 }).then((page) => page.results.filter((item) => item.isin === isin)),
      searchInstrumentCards(isin, 20).then((value) => value.results).catch((reason) => { if (current) setSourceError(errorMessage(reason)); return []; }),
    ]).then(([archive, found]) => {
      if (!current) return;
      const used = new Set<string>();
      const fromSource: ListingRow[] = found.map((result, index) => {
        const match = archive.find((item) => !used.has(item.id) && matches(result, item)) ?? null;
        if (match) used.add(match.id);
        return { key: `source-${index}`, market: result.exchange || "—", ticker: result.symbol || "—", currency: result.currency || "—", card: match };
      });
      // Le schede in archivio che la fonte non elenca restano visibili.
      const extra = archive.filter((item) => !used.has(item.id)).map((item) => ({ key: item.id, market: item.exchange || "—",
        ticker: item.canonical_symbol || item.yahoo_symbol || "—", currency: item.currency || "—", card: item }));
      const all = [...fromSource, ...extra];
      all.sort((a, b) => Number(b.card?.id === card.id) - Number(a.card?.id === card.id));
      setRows(all);
    }).catch((reason) => { if (current) setSourceError(errorMessage(reason)); });
    return () => { current = false; };
  }, [card.id, card.isin]);

  const replaceable = rows?.some((row) => row.card && row.card.id !== card.id && row.currency === card.currency);
  return <Card title="Altri listing dello stesso ISIN" aside={<button type="button" className="button button-small" disabled={!replaceable}
    onClick={() => onReplace()}><Icon name="swap" />Sostituisci nei miei utilizzi</button>}>
    {!rows ? <p className="empty-state">Carico i listing…</p> : <table className="data-table listings-table">
      <thead><tr><th>Mercato</th><th>Ticker</th><th>Valuta</th><th>Scheda</th><th className="num" /></tr></thead>
      <tbody>{rows.map((row) => {
        const self = row.card?.id === card.id;
        const otherCurrency = row.currency !== card.currency;
        return <tr key={row.key}>
          <td><strong>{row.market}</strong> {self ? <Pill tone="neutral">questa</Pill> : null}</td>
          <td>{row.ticker}</td>
          <td>{row.currency}</td>
          <td className={row.card ? undefined : "muted"}>{row.card
            ? `presente · ${inUse(row.card) ? "la usi tu" : "non la usi"}${row.card.status === "archived" ? " · archiviata" : ""}`
            : `non in archivio${otherCurrency ? " · altra valuta" : ""}`}</td>
          <td className="num">{self ? null : row.card
            ? <span className="row-buttons">
              {!otherCurrency && inUse(card) ? <button type="button" className="button button-small button-quiet" onClick={() => onReplace(row.card!.id)}>Sostituisci</button> : null}
              <Link className="button button-small button-quiet" to={`/instruments/${row.card.id}`}>Apri</Link>
            </span>
            : isAdmin ? <Link className="button button-small" to={`/instruments/new?isin=${encodeURIComponent(card.isin!)}&listingOf=${card.id}`}>Aggiungi listing</Link> : null}</td>
        </tr>;
      })}</tbody>
    </table>}
    <p className="chart-note">{sourceError ? `Elenco della fonte non disponibile (${sourceError}): restano le schede in archivio. `
      : "Elenco letto da Morningstar. "}Si sostituisce solo con un listing presente e nella stessa valuta; la vecchia scheda resta.</p>
  </Card>;
}
