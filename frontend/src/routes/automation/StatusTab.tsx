import type { CSSProperties, ReactNode } from "react";
import { Link } from "react-router-dom";

import Icon from "../../components/ui/Icon";
import { Card, MeasureStrip, type Measure } from "../../components/ui/Layout";
import { formatTime } from "../../lib/format";
import type { AutomationDay, AutomationOverview, AutomationSummary } from "../../types/automation";
import { formatWhen } from "../users/model";
import { TARGETS, WEEKDAYS, formatMoment, marketName, plural, watchList, type Watch } from "./model";

/**
 * Lo stato delle automazioni: i prossimi appuntamenti, la giornata disegnata
 * su 24 ore, gli strumenti da guardare e l'ultimo esito per tipo.
 */
export function StatusTab({ data, onPickMarket }: {
  data: AutomationOverview;
  /** "Scegli il mercato": apre la scheda Strumenti su quello strumento. */
  onPickMarket: (name: string) => void;
}) {
  const watch = watchList(data.cards);
  return <>
    <MeasureStrip className="automation-band" items={appointments(data, watch)} />
    {data.day ? <DayCard day={data.day} data={data} /> : null}
    <WatchCard items={watch} onPickMarket={onPickMarket} />
    {data.summary?.length ? <div className="kind-cards">
      {data.summary.map((row) => <KindCard key={row.target} row={row} />)}
    </div> : null}
  </>;
}

function earliest(values: (string | null | undefined)[]): string | null {
  const times = values.filter((value): value is string => Boolean(value)).sort((a, b) => Date.parse(a) - Date.parse(b));
  return times[0] ?? null;
}

function appointments(data: AutomationOverview, watch: Watch[]): Measure[] {
  const { policy } = data;
  const off = "spento";
  const history = earliest(data.cards.map((card) => card.next_history_at));
  const holdings = earliest(data.cards.map((card) => card.next_holdings_at));
  const errors = watch.filter((item) => item.tone === "loss").length;
  const backup = data.backup;
  const word = (value: ReactNode, warn = false) => <span className={`automation-word${warn ? " automation-word-warn" : ""}`}>{value}</span>;
  return [
    {
      label: "Storico e cambi",
      value: word(policy.enabled && (policy.history_enabled || policy.fx_enabled) ? formatMoment(history ?? data.day?.history.at) : off),
      detail: `ultima seduta chiusa · ${policy.timezone}`
    },
    {
      label: "Prezzi correnti",
      value: word(policy.enabled && policy.quotes_enabled ? `ogni ${policy.quote_interval_minutes} minuti` : off),
      detail: !policy.enabled || !policy.quotes_enabled ? "durante le contrattazioni"
        : data.next_quote_at ? `prossimo ${formatMoment(data.next_quote_at)}`
          : data.users_present ? "a borsa chiusa si aspetta l'apertura" : "solo con qualcuno collegato"
    },
    {
      label: "Holdings",
      value: word(policy.enabled && policy.holdings_enabled ? holdings ? formatMoment(holdings) : "nessuna in programma" : off),
      detail: `una volta a settimana, il ${WEEKDAYS[policy.holdings_weekday]}`
    },
    ...(data.crypto ? [{
      label: "Cripto",
      value: word(data.crypto.next_at ? formatMoment(data.crypto.next_at) : off,
        [data.crypto.prices, ...data.crypto.balances].some((state) => state?.status === "error")),
      detail: `prezzi e saldi, ogni giorno alle ${data.crypto.time}`
    }] : []),
    {
      label: "Backup",
      value: word(backup?.enabled ? formatMoment(backup.next_at) : off, backup?.last_status === "error"),
      detail: backup?.last_status === "error" ? "l'ultimo non è riuscito"
        : <Link to="/users?tab=backup">{backup?.enabled ? `ogni giorno alle ${backup.time}` : "si accende da Backup"}</Link>
    },
    {
      label: "Da guardare",
      value: word(watch.length ? plural(watch.length, "strumento", "strumenti") : "niente", watch.length > 0),
      detail: watch.length ? `${plural(errors, "errore", "errori")}, ${watch.length - errors} in attesa o da scegliere` : "tutti gli esiti sono in ordine"
    }
  ];
}

const tone = (status: string) =>
  status === "error" || status === "interrupted" ? "ko"
    : status === "pending" || status === "unavailable" || status === "running" ? "wait" : "ok";

/** La giornata su 24 ore: sedute, presenza, giri eseguiti (pieni) e previsti (tratteggiati). */
function DayCard({ day, data }: { day: AutomationDay; data: AutomationOverview }) {
  const start = Date.parse(day.start);
  const span = Date.parse(day.end) - start;
  const now = Date.parse(day.now);
  const at = (value: string) => Math.min(100, Math.max(0, ((Date.parse(value) - start) / span) * 100));
  const inDay = (value: string | null | undefined): value is string =>
    Boolean(value) && Date.parse(value!) >= start && Date.parse(value!) < start + span;
  const bar = (from: string, to: string, className: string, title: string, key: string) =>
    <span key={key} className={className} title={title} style={{ left: `${at(from)}%`, width: `${Math.max(at(to) - at(from), 0.3)}%` } as CSSProperties} />;
  const tick = (when: string, className: string, title: string, key: string) =>
    <span key={key} className={`tick ${className}`} title={title} style={{ left: `${at(when)}%` }} />;
  const marks = (targets: string[], small = false) => targets.flatMap((target) => (day.runs[target] ?? []).map((mark) =>
    tick(mark.at, `${tone(mark.status)}${small ? " tick-small" : ""}`, `${TARGETS[target]} alle ${formatTime(mark.at)}`, `${target}-${mark.at}`)));
  const { policy, backup } = data;
  const date = new Date(`${day.date}T12:00:00`).toLocaleDateString("it-IT", { weekday: "long", day: "numeric", month: "long" });

  const lanes: [string, ReactNode][] = [
    ...day.markets.map((market) => [marketName(market.calendar), market.sessions.map((session, index) => <span key={index}>
      {bar(session.start, session.end, "sess", `Seduta ${formatTime(session.start)}–${formatTime(session.end)}`, "s")}
      {session.quotes_start !== session.start || session.quotes_end !== session.end
        ? bar(session.quotes_start, session.quotes_end, "sess sess-window", `Prezzi correnti ${formatTime(session.quotes_start)}–${formatTime(session.quotes_end)}`, "w") : null}
    </span>)] as [string, ReactNode]),
    ["Collegati", day.presence.map((period, index) => bar(period.start, period.end, "sess dim", `Collegati ${formatTime(period.start)}–${formatTime(period.end)}`, String(index)))],
    ["Prezzi correnti", <>{marks(["quotes"], true)}{inDay(data.next_quote_at) ? tick(data.next_quote_at, "future tick-small", `Previsto alle ${formatTime(data.next_quote_at)}`, "next") : null}</>],
    ["Storico e cambi", <>{marks(["history", "fx"])}
      {day.history.at ? tick(day.history.at, "future", `Giro previsto alle ${formatTime(day.history.at)}`, "next") : null}
      {day.history.retries.map((when) => tick(when, "future future-wait tick-small", `Nuovo tentativo alle ${formatTime(when)}`, when))}</>]
  ];
  if (policy.holdings_enabled || day.runs.holdings?.length) lanes.push(["Holdings", marks(["holdings"])]);
  const cryptoNext = data.crypto?.next_at;
  if (data.crypto || day.runs.crypto_prices?.length || day.runs.crypto_balances?.length) {
    lanes.push(["Cripto", <>{marks(["crypto_prices", "crypto_balances"])}{inDay(cryptoNext) && Date.parse(cryptoNext!) > now
      ? tick(cryptoNext!, "future", `Giro cripto previsto alle ${formatTime(cryptoNext)}`, "next") : null}</>]);
  }
  if (backup?.enabled || day.runs.backup?.length) {
    lanes.push(["Backup", <>{marks(["backup"])}{inDay(backup?.next_at) && Date.parse(backup!.next_at!) > now
      ? tick(backup!.next_at!, "future", `Backup previsto alle ${formatTime(backup!.next_at)}`, "next") : null}</>]);
  }

  return <Card title={`Oggi, ${date}`} className="automation-day-card" aside={<span className="legend">
    <span><i className="legend-swatch legend-session" />sessione di borsa</span>
    <span><i className="legend-swatch legend-presence" />qualcuno collegato</span>
    <span><i className="legend-swatch legend-done" />eseguito</span>
    <span><i className="legend-swatch legend-planned" />previsto</span>
  </span>}>
    <div className="day-chart" role="group" aria-label={`La giornata delle automazioni, ${date}`}>
      <div className="day-axis" aria-hidden="true">
        {[0, 3, 6, 9, 12, 15, 18, 21, 24].map((hour) => <span key={hour} style={{ left: `${(hour / 24) * 100}%` }}>{String(hour).padStart(2, "0")}</span>)}
      </div>
      {lanes.map(([name, content]) => <div className="day-lane" key={name}><b>{name}</b><div className="day-track">{content}</div></div>)}
      {now >= start && now < start + span ? <span className="day-now" style={{ "--at": at(day.now) / 100 } as CSSProperties}><span>ora</span></span> : null}
    </div>
    <p className="card-note">
      {policy.enabled
        ? <>Alle {policy.history_time} lo storico prende l&apos;ultima seduta chiusa di ogni borsa. Le chiusure non ancora pubblicate si richiedono ogni {policy.history_retry_minutes} minuti (in ambra) fino al giro successivo. I prezzi correnti partono all&apos;arrivo di qualcuno, anche a borsa chiusa, poi seguono le contrattazioni.</>
        : <>Gli aggiornamenti automatici sono spenti: si vedono solo i giri già fatti{backup?.enabled ? " e il backup, che ha un interruttore suo" : ""}.</>}
    </p>
  </Card>;
}

function WatchCard({ items, onPickMarket }: { items: Watch[]; onPickMarket: (name: string) => void }) {
  return <Card title="Da guardare" aside="esiti che non si sistemano da soli" flush={items.length > 0}>
    {items.length ? <div className="table-scroll"><table className="data-table automation-watch">
      <tbody>{items.map((item) => <tr key={item.card.card_id}>
        <td className={`watch-icon watch-${item.tone}`}><Icon name={item.tone === "loss" ? "x" : "warn"} /></td>
        <td><Link to={`/instruments/${item.card.card_id}`}><b>{item.card.name}</b></Link><span className="sub">{item.reason}</span></td>
        <td className="num">{item.action === "diagnostics" ? <Link className="button button-small" to="/diagnostics">Diagnostica</Link>
          : item.action === "market" ? <button className="button button-small" type="button" onClick={() => onPickMarket(item.card.name)}>Scegli il mercato</button>
            : <span className="small muted">si riprova da solo</span>}</td>
      </tr>)}</tbody>
    </table></div> : <p className="muted">Nessuno strumento da guardare: gli ultimi esiti sono riusciti o non servivano.</p>}
  </Card>;
}

const PARTS: [string[], string, string, string][] = [
  [["updated"], "var(--measured)", "aggiornato", "aggiornati"],
  [["unchanged", "skipped"], "var(--chart-cash)", "invariato", "invariati"],
  [["pending", "unavailable", "running"], "var(--estimate)", "in attesa", "in attesa"],
  [["error", "interrupted"], "var(--loss)", "errore", "errori"]
];

function KindCard({ row }: { row: AutomationSummary }) {
  const parts = PARTS
    .map(([statuses, color, one, many]) => {
      const value = statuses.reduce((sum, status) => sum + (row.counts[status] ?? 0), 0);
      return { color, label: value === 1 ? one : many, value };
    })
    .filter((part) => part.value > 0);
  const total = parts.reduce((sum, part) => sum + part.value, 0);
  const title = row.target === "quotes" ? "Prezzi correnti" : TARGETS[row.target];
  return <div className="kind-card">
    <span className="label">{title}</span>
    <b>{row.at ? formatWhen(row.at) : "mai eseguito"}</b>
    <div className="stack-bar stack-bar-thin" role="img"
      aria-label={`${title}: ${total ? parts.map((part) => `${part.value} ${part.label}`).join(", ") : "nessun esito"}`}>
      {parts.map((part) => <span key={part.label} style={{ width: `${(part.value / total) * 100}%`, background: part.color }} />)}
    </div>
    <div className="legend">
      {parts.length ? parts.map((part) => <span key={part.label}><i className="legend-dot" style={{ background: part.color }} />
        <b className="figure">{part.value}</b> {row.target === "fx" && part.color === "var(--measured)" && row.keys.length ? row.keys.join(", ") : part.label}</span>)
        : <span>nessun esito</span>}
    </div>
  </div>;
}
