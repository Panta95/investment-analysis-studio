import { useState } from "react";
import { Link } from "react-router-dom";

import { holdingsPolicyLabels } from "../../components/HoldingsPolicyControl";
import { Pill } from "../../components/ui/Pill";
import type { AutomationOverview, AutomationPolicy } from "../../types/automation";
import { cardOutcomes, formatMoment, marketLabel, watchList, type Mini } from "./model";

const MINI_LABELS = ["Storico", "Prezzo corrente", "Holdings"];
const MINI_STATES: Record<Mini, string> = { ok: "riuscito", wait: "in attesa", ko: "errore", off: "non previsto", none: "mai eseguito" };

/** Le borse conosciute prima, poi tutte le altre: l'elenco completo è lungo. */
export function orderedCalendars(names: string[]): string[] {
  const known = names.filter((name) => marketLabel(name) !== name);
  return [...known, ...names.filter((name) => marketLabel(name) === name)];
}

/**
 * Gli strumenti in tabella: mercato scelto nella riga, i tre esiti in
 * miniatura (storico, prezzo, holdings) e i prossimi appuntamenti.
 */
export function InstrumentsTab({ data, draft, onPatch, query, onQuery }: {
  data: AutomationOverview;
  draft: AutomationPolicy;
  onPatch: (changes: Partial<AutomationPolicy>) => void;
  query: string;
  onQuery: (value: string) => void;
}) {
  const [onlyIssues, setOnlyIssues] = useState(false);
  const watched = new Map(watchList(data.cards).map((item) => [item.card.card_id, item]));
  const needle = query.trim().toLocaleLowerCase();
  const rows = data.cards
    .filter((card) => !needle || card.name.toLocaleLowerCase().includes(needle))
    .filter((card) => !onlyIssues || watched.has(card.card_id));
  const calendars = orderedCalendars(data.calendars);

  function chooseCalendar(cardId: string, value: string) {
    const overrides = { ...draft.card_calendars };
    if (value) overrides[cardId] = value;
    else delete overrides[cardId];
    onPatch({ card_calendars: overrides });
  }

  return <section className="card">
    <div className="automation-toolbar">
      <label className="field-stack compact-field automation-search">
        <span className="sr-only">Cerca uno strumento</span>
        <input type="search" value={query} placeholder="Cerca per nome" aria-label="Cerca uno strumento" onChange={(event) => onQuery(event.target.value)} />
      </label>
      <label className="check-line"><input type="checkbox" checked={onlyIssues} onChange={(event) => setOnlyIssues(event.target.checked)} />Solo da guardare ({watched.size})</label>
      <span className="legend automation-mini-legend">
        {["S", "P", "H"].map((letter, index) => <span key={letter}><span className="mini-results"><i className="ok">{letter}</i></span>{MINI_LABELS[index].toLocaleLowerCase()}</span>)}
      </span>
    </div>
    <div className="table-scroll">
      <table className="data-table automation-instruments">
        <thead><tr><th>Strumento</th><th>Mercato e calendario</th><th>Ultimi esiti</th><th>Prossimo storico</th><th>Prossimo prezzo</th><th>Prossime holdings</th></tr></thead>
        <tbody>
          {rows.map((card) => {
            const watch = watched.get(card.card_id);
            const outcomes = cardOutcomes(card);
            const automatic = card.fallback ? `Automatico · predefinito, ${marketLabel(card.history_calendar)}` : `Automatico · ${marketLabel(card.history_calendar)}`;
            const holdingsPolicy = card.holdings_download_policy ?? "enabled";
            return <tr key={card.card_id}>
              <td>
                <Link to={`/instruments/${card.card_id}`}><b>{card.name}</b></Link>
                {watch ? <span className={`sub automation-reason-${watch.tone}`}>{watch.reason}</span> : null}
                {card.quote_calendar !== card.history_calendar ? <span className="sub">Prezzo corrente da {marketLabel(card.quote_calendar)}</span> : null}
              </td>
              <td>
                <span className="automation-market">
                  <select aria-label={`Calendario · ${card.name}`} value={draft.card_calendars[card.card_id] ?? ""}
                    onChange={(event) => chooseCalendar(card.card_id, event.target.value)}>
                    <option value="">{automatic}</option>
                    {calendars.map((name) => <option value={name} key={name}>{marketLabel(name)}</option>)}
                  </select>
                  {card.fallback && !draft.card_calendars[card.card_id] ? <Pill tone="estimate">predefinito</Pill> : null}
                </span>
              </td>
              <td>
                <span className="mini-results" role="img" aria-label={outcomes.map((outcome, index) => `${MINI_LABELS[index]}: ${MINI_STATES[outcome]}`).join(", ")}>
                  {outcomes.map((outcome, index) => <i key={index} className={outcome} title={`${MINI_LABELS[index]}: ${MINI_STATES[outcome]}`}>{"SPH"[index]}</i>)}
                </span>
              </td>
              <td className="figure">{formatMoment(card.next_history_at)}</td>
              <td className="figure">{formatMoment(card.next_quote_at)}</td>
              <td className="figure">{holdingsPolicy === "enabled" ? formatMoment(card.next_holdings_at) : <span className="muted">{holdingsPolicyLabels[holdingsPolicy]}</span>}</td>
            </tr>;
          })}
          {!rows.length ? <tr><td colSpan={6} className="muted">{data.cards.length ? "Nessuno strumento con questi filtri." : "Nessuno strumento in archivio."}</td></tr> : null}
        </tbody>
      </table>
    </div>
    <p className="card-note">Orari nel fuso del dispositivo. Il calendario si cambia nella riga e si salva con le impostazioni. Le holdings di uno strumento con il download disattivato non hanno un prossimo appuntamento; i prezzi correnti si leggono solo con qualcuno collegato.</p>
  </section>;
}
