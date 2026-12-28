import { getBalanceHistory, getCashflow } from "../../api/accounts";
import { periodRange } from "../../components/CashflowPanel";
import { todayIsoDate } from "../../lib/dates";
import { formatCurrency, formatDate, plural } from "../../lib/format";
import { useAsyncResource } from "../../hooks/useAsyncResource";
import type { AccountSummary, BalanceHistory } from "../../types/wealth";

/**
 * Il saldo grande con la sua linea degli ultimi dodici mesi, e accanto entrate
 * e uscite dello stesso periodo. La linea è a gradini: il saldo cambia solo nei
 * giorni dei movimenti.
 */
export default function BalanceCard({ account, version }: { account: AccountSummary; version: number }) {
  // Ognuna delle due parti manca da sola: un errore non spegne l'altra.
  const { data } = useAsyncResource(() => {
    const range = periodRange("12m");
    return Promise.all([
      getBalanceHistory(account.id, range.from).catch(() => null),
      getCashflow({ dateFrom: range.from, dateTo: range.to, accountId: account.id }).catch(() => null),
    ]);
  }, [account.id, version]);
  const [history, flows] = data ?? [null, null];

  return <section className="card balance-card">
    <div className="balance-figures">
      <span className="label">Saldo al {formatDate(todayIsoDate())}</span>
      <strong className={`figure figure-hero${account.balance < 0 ? " loss" : ""}`}>{formatCurrency(account.balance, account.currency)}</strong>
      <span className="small muted">
        {plural(account.movement_count, "movimento", "movimenti")}
        {account.last_movement_date ? ` · ultimo il ${formatDate(account.last_movement_date)}` : ""}
      </span>
      {account.currency !== "EUR" && account.balance_eur != null ? <span className="small muted">≈ {formatCurrency(account.balance_eur)}</span> : null}
      <dl className="balance-flows">
        <div><dt>Entrate 12 mesi</dt><dd className="figure">{flows ? formatCurrency(flows.income) : "…"}</dd></div>
        <div><dt>Uscite 12 mesi</dt><dd className="figure">{flows ? formatCurrency(flows.expense) : "…"}</dd></div>
      </dl>
    </div>
    <BalanceChart history={history} currency={account.currency} />
  </section>;
}

const W = 900, H = 150, LEFT = 52, BOTTOM = 20;

function BalanceChart({ history, currency }: { history: BalanceHistory | null; currency: string }) {
  if (!history) return <div className="balance-chart" aria-busy="true" />;
  // «903 USD» è più largo di «903 €»: le etichette dell'asse non vanno tagliate.
  const left = currency === "EUR" ? LEFT : LEFT + 22;
  const today = todayIsoDate();
  const points = [...history.points];
  if (!points.length) return <div className="balance-chart"><p className="empty-state">Nessun movimento negli ultimi dodici mesi.</p></div>;
  const last = points[points.length - 1];
  if (last.date < today) points.push({ date: today, balance: last.balance });
  const time = (date: string) => new Date(`${date}T00:00:00`).getTime();
  const start = time(points[0].date), end = Math.max(time(today), start + 1);
  const values = points.map((point) => point.balance);
  const low = Math.min(0, ...values), high = Math.max(...values, 0);
  const span = high - low || 1;
  const x = (date: string) => left + ((time(date) - start) / (end - start)) * (W - left - 8);
  const y = (value: number) => 8 + (1 - (value - low) / span) * (H - BOTTOM - 16);
  // A gradini: il saldo resta fermo fino al movimento successivo.
  const line = points.map((point, index) => {
    const px = x(point.date).toFixed(1), py = y(point.balance).toFixed(1);
    return index === 0 ? `M${px},${py}` : `H${px}V${py}`;
  }).join("");
  const baseline = y(Math.max(low, 0)).toFixed(1);
  const area = `${line}V${baseline}H${x(points[0].date).toFixed(1)}Z`;
  const ticks = [low, (low + high) / 2, high];
  const compact = new Intl.NumberFormat("it-IT", { notation: "compact", maximumFractionDigits: 0 });
  const tail = points[points.length - 1];
  return <div className="balance-chart">
    <svg viewBox={`0 0 ${W} ${H}`} role="img"
      aria-label={`Saldo da ${formatDate(points[0].date)}: da ${formatCurrency(points[0].balance, currency)} a ${formatCurrency(tail.balance, currency)}`}>
      {ticks.map((tick, index) => <g key={index}>
        <line x1={left} x2={W - 8} y1={y(tick)} y2={y(tick)} className="balance-grid" />
        <text x={left - 8} y={y(tick) + 4} textAnchor="end" className="balance-tick">{compact.format(tick)} {currency === "EUR" ? "€" : currency}</text>
      </g>)}
      <path d={area} className="balance-area" />
      <path d={line} className="balance-line" vectorEffect="non-scaling-stroke" />
      <text x={left} y={H - 4} className="balance-tick">{formatDate(points[0].date)}</text>
      <text x={W - 8} y={H - 4} textAnchor="end" className="balance-tick">oggi</text>
    </svg>
  </div>;
}
