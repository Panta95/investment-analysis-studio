import type { CSSProperties } from "react";

import { Card } from "../../components/ui/Layout";
import Switch from "../../components/ui/Switch";
import type { AutomationOverview, AutomationPolicy } from "../../types/automation";
import { orderedCalendars } from "./InstrumentsTab";
import { WEEKDAYS, marketLabel } from "./model";

const ZONES = ["Europe/Rome", "Europe/London", "Europe/Berlin", "Europe/Zurich", "America/New_York", "UTC"];

const OPTIONS: [keyof AutomationPolicy, string, string][] = [
  ["history_enabled", "Prezzi storici", "Le serie per andamento, analisi e valori alla data"],
  ["quotes_enabled", "Prezzi correnti", "Azioni, ETF e certificati, solo con qualcuno collegato"],
  ["fx_enabled", "Cambi in euro", "Solo le valute in uso, con lo storico"],
  ["holdings_enabled", "Holdings di ETF e fondi", "Le composizioni, una volta a settimana"]
];

const CRYPTO_OPTIONS: [keyof AutomationPolicy, string, string][] = [
  ["crypto_prices_enabled", "Prezzi delle cripto", "Yahoo e CoinGecko, con il cambio del dollaro"],
  ["crypto_balances_enabled", "Saldi delle cripto", "Wallet dalle catene, exchange in sola lettura"]
];

/**
 * Le impostazioni in card: cosa aggiornare, gli appuntamenti, le fasce di
 * mercato in tabella e la conservazione delle holdings disegnata. Le modifiche
 * vanno nella barra in fondo, insieme ai mercati scelti nella scheda Strumenti.
 */
export function SettingsTab({ data, draft, onPatch }: {
  data: AutomationOverview;
  draft: AutomationPolicy;
  onPatch: (changes: Partial<AutomationPolicy>) => void;
}) {
  const zones = ZONES.includes(draft.timezone) ? ZONES : [draft.timezone, ...ZONES];
  const used = new Set(data.cards.flatMap((card) => [card.history_calendar, card.quote_calendar]));
  const markets = orderedCalendars([...new Set([...used, ...Object.keys(draft.market_windows)])].sort());
  const hours = data.market_hours ?? {};
  const retention = draft.retention;

  function setWindow(name: string, window: { start: string; end: string } | null) {
    const windows = { ...draft.market_windows };
    if (window) windows[name] = window;
    else delete windows[name];
    onPatch({ market_windows: windows });
  }

  return <div className="automation-settings">
    <Card title="Cosa aggiornare">
      <div className="opt-list">
        {OPTIONS.map(([key, label, hint]) => <div className="opt" key={key}>
          <b>{label}</b><small>{hint}</small>
          <Switch checked={Boolean(draft[key])} onChange={(checked) => onPatch({ [key]: checked })}><span className="sr-only">{label}</span></Switch>
        </div>)}
      </div>
      {!draft.enabled ? <p className="card-note">Gli aggiornamenti automatici sono spenti: queste scelte valgono quando li accendi dalla testata.</p> : null}
    </Card>

    {data.crypto ? <Card title="Cripto" aside={`${data.crypto.users} ${data.crypto.users === 1 ? "utente" : "utenti"} con la sezione accesa`}>
      <div className="opt-list">
        {CRYPTO_OPTIONS.map(([key, label, hint]) => <div className="opt" key={key}>
          <b>{label}</b><small>{hint}</small>
          <Switch checked={Boolean(draft[key])} onChange={(checked) => onPatch({ [key]: checked })}><span className="sr-only">{label}</span></Switch>
        </div>)}
      </div>
      <div className="form-grid automation-form">
        <label className="field-stack compact-field"><span>Ogni giorno alle</span>
          <input type="time" required value={draft.crypto_time} onChange={(event) => onPatch({ crypto_time: event.target.value })} />
          <small>anche sabato e domenica · {draft.timezone}</small></label>
      </div>
      <p className="card-note">Il mercato non chiude mai: i prezzi prendono la chiusura dell&apos;ultimo giorno UTC, i saldi rileggono wallet ed exchange di chi usa la sezione. Una chiusura non ancora pubblicata, o un fornitore che non risponde, si riprova come lo storico.</p>
    </Card> : null}

    <Card title="Appuntamenti" aside="tutte le schede, tutti gli utenti">
      <div className="form-grid automation-form">
        <label className="field-stack compact-field"><span>Orario dello storico e dei cambi</span>
          <input type="time" required value={draft.history_time} onChange={(event) => onPatch({ history_time: event.target.value })} /></label>
        <label className="field-stack compact-field"><span>Fuso orario</span>
          <select value={draft.timezone} onChange={(event) => onPatch({ timezone: event.target.value })}>
            {zones.map((zone) => <option key={zone}>{zone}</option>)}
          </select></label>
        <label className="field-stack compact-field"><span>Chiusure in ritardo: riprova ogni</span>
          <input className="figure" type="number" min={15} max={1440} required value={draft.history_retry_minutes}
            onChange={(event) => onPatch({ history_retry_minutes: Number(event.target.value) })} />
          <small>minuti, da 15 a 1.440</small></label>
        <label className="field-stack compact-field"><span>Prezzi correnti ogni</span>
          <input className="figure" type="number" min={5} max={1440} required value={draft.quote_interval_minutes}
            onChange={(event) => onPatch({ quote_interval_minutes: Number(event.target.value) })} />
          <small>minuti, solo durante le contrattazioni</small></label>
        <label className="field-stack compact-field"><span>Holdings il</span>
          <select value={draft.holdings_weekday} onChange={(event) => onPatch({ holdings_weekday: Number(event.target.value) })}>
            {WEEKDAYS.map((day, index) => <option value={index} key={day}>{day}</option>)}
          </select>
          <small>al primo giro storico utile</small></label>
        <label className="field-stack compact-field"><span>Calendario se il listing è sconosciuto</span>
          <select value={draft.default_calendar} onChange={(event) => onPatch({ default_calendar: event.target.value })}>
            {orderedCalendars(data.calendars).map((name) => <option value={name} key={name}>{marketLabel(name)}</option>)}
          </select></label>
      </div>
      <p className="card-note">Lo storico prende l&apos;ultima seduta già chiusa all&apos;orario scelto: alle 19:00 quella del giorno per Milano, la precedente per New York. I NAV dei fondi arrivano spesso il giorno dopo: una chiusura non ancora pubblicata si richiede di nuovo a ogni intervallo, fino al giro successivo.</p>
    </Card>

    <Card title="Fasce di mercato" aside="orari locali della borsa · possono solo restringere la sessione" className="automation-wide" flush>
      <div className="table-scroll">
        <table className="data-table automation-windows">
          <thead><tr><th>Mercato</th><th>Sessione regolare</th><th>Prezzi correnti dalle</th><th>alle</th><th><span className="sr-only">Azione</span></th></tr></thead>
          <tbody>
            {markets.map((name) => {
              const window = draft.market_windows[name];
              const regular = hours[name];
              return <tr key={name}>
                <td><b>{marketLabel(name)}</b>{used.has(name) ? null : <span className="sub">nessuno strumento lo usa</span>}</td>
                <td className="figure muted">{regular ? `${regular.open} – ${regular.close}` : "—"}</td>
                {window ? <>
                  <td><input className="figure" type="time" required aria-label={`Inizio · ${name}`} value={window.start}
                    onChange={(event) => setWindow(name, { ...window, start: event.target.value })} /></td>
                  <td><input className="figure" type="time" required aria-label={`Fine · ${name}`} value={window.end}
                    onChange={(event) => setWindow(name, { ...window, end: event.target.value })} /></td>
                </> : <td colSpan={2} className="muted">intera sessione</td>}
                <td className="num">{window
                  ? <button type="button" className="button button-small button-quiet" onClick={() => setWindow(name, null)}>Intera sessione<span className="sr-only"> · {name}</span></button>
                  : <button type="button" className="button button-small button-quiet" onClick={() => setWindow(name, { start: regular?.open ?? "09:00", end: regular?.close ?? "17:30" })}>Restringi<span className="sr-only"> · {name}</span></button>}</td>
              </tr>;
            })}
          </tbody>
        </table>
      </div>
      <p className="card-note">Festività, pause e chiusure anticipate sono già nei calendari. Senza una fascia vale l&apos;intera sessione regolare.</p>
    </Card>

    <Card title="Conservazione delle holdings" aside="sulla data del portafoglio" className="automation-wide">
      <RetentionBar weekly={retention.weekly_months} monthly={retention.monthly_months} quarterly={retention.quarterly_years} />
      <div className="form-grid automation-retention-fields">
        <label className="field-stack compact-field"><span>Settimanale fino a</span>
          <input className="figure" type="number" min={1} max={120} required value={retention.weekly_months}
            onChange={(event) => onPatch({ retention: { ...retention, weekly_months: Number(event.target.value) } })} />
          <small>mesi</small></label>
        <label className="field-stack compact-field"><span>Mensile fino a</span>
          <input className="figure" type="number" min={retention.weekly_months} max={120} required value={retention.monthly_months}
            onChange={(event) => onPatch({ retention: { ...retention, monthly_months: Number(event.target.value) } })} />
          <small>mesi</small></label>
        <label className="field-stack compact-field"><span>Trimestrale fino a</span>
          <input className="figure" type="number" min={1} max={100} required value={retention.quarterly_years}
            onChange={(event) => onPatch({ retention: { ...retention, quarterly_years: Number(event.target.value) } })} />
          <small>anni</small></label>
      </div>
      <p className="card-note">Si tiene la più recente di ogni periodo; le altre si eliminano anche dall&apos;archivio. Gli import CSV e la composizione scelta a mano restano sempre; una composizione identica con la stessa data non si duplica.</p>
    </Card>
  </div>;
}

/** Le quattro finestre della conservazione, larghe in proporzione ai mesi (con un minimo leggibile). */
function RetentionBar({ weekly, monthly, quarterly }: { weekly: number; monthly: number; quarterly: number }) {
  const months = quarterly * 12;
  const parts: [string, string, number, string][] = [
    ["una a settimana", `fino a ${weekly} ${weekly === 1 ? "mese" : "mesi"}`, weekly, "retention-weekly"],
    ["una al mese", `fino a ${monthly} mesi`, Math.max(monthly - weekly, 0), "retention-monthly"],
    ["una a trimestre", `fino a ${quarterly} ${quarterly === 1 ? "anno" : "anni"}`, Math.max(months - monthly, 0), "retention-quarterly"],
    ["una all'anno", "oltre", months * 0.4, "retention-yearly"]
  ];
  return <div className="retention-bar" role="img" aria-label={parts.map(([what, until]) => `${what} ${until}`).join(", ")}>
    {parts.map(([what, until, size, className]) => <div key={className} className={className} style={{ "--grow": Math.max(size, months * 0.12) } as CSSProperties}>
      <span>{what}</span><b>{until}</b>
    </div>)}
  </div>;
}
