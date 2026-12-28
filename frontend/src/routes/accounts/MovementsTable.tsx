import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { deleteMovement, deleteTransfer, listMovements, movementsExportUrl } from "../../api/accounts";
import { invalidPeriod, ledgerQuery, type MovementFilters } from "../../api/ledgerFilters";
import { useConfirm } from "../../components/ConfirmDialog";
import { SignedFigure } from "../../components/ui/Figure";
import Icon from "../../components/ui/Icon";
import { Card } from "../../components/ui/Layout";
import { MoreMenu, type MenuItem } from "../../components/ui/Menu";
import WarnStrip from "../../components/ui/WarnStrip";
import { useHistory } from "../../history/HistoryProvider";
import { usePersistentPreference } from "../../hooks/usePersistentPreference";
import { isoDateDaysAgo, todayIsoDate } from "../../lib/dates";
import { errorMessage, formatCurrency, formatDate, formatInteger } from "../../lib/format";
import type { AccountSummary, Movement, MovementCategory, MovementOrigin, NegativeBalance } from "../../types/wealth";
import { categoryOf, KIND_COLORS, ORIGINS, originOf } from "./model";

const PAGE_SIZE = 100;

type Period = "" | "30d" | "3m" | "ytd" | "last-year" | "custom";
const PERIODS: { value: Period; label: string }[] = [
  { value: "", label: "Tutto" },
  { value: "30d", label: "Ultimi 30 giorni" },
  { value: "3m", label: "Ultimi 3 mesi" },
  { value: "ytd", label: "Anno in corso" },
  { value: "last-year", label: "Anno scorso" },
  { value: "custom", label: "Intervallo…" }
];

function periodDates(period: Period, from: string, to: string): Pick<MovementFilters, "dateFrom" | "dateTo"> {
  const year = new Date().getFullYear();
  switch (period) {
    case "30d": return { dateFrom: isoDateDaysAgo(30), dateTo: todayIsoDate() };
    case "3m": return { dateFrom: isoDateDaysAgo(91), dateTo: todayIsoDate() };
    case "ytd": return { dateFrom: `${year}-01-01`, dateTo: todayIsoDate() };
    case "last-year": return { dateFrom: `${year - 1}-01-01`, dateTo: `${year - 1}-12-31` };
    case "custom": return { dateFrom: from, dateTo: to };
    default: return {};
  }
}

/**
 * Il registro dei movimenti: filtri su una riga (che si applicano subito),
 * Esporta, e una riga per movimento con la sua origine. Le righe nate da
 * operazioni, imposte e giroconti si correggono dalla loro origine: il menu
 * della riga porta lì.
 */
export default function MovementsTable({ account, categories, version, onEdit, onChanged }: {
  account: AccountSummary;
  categories: MovementCategory[];
  version: number;
  onEdit: (movement: Movement) => void;
  onChanged: (message: string) => void | Promise<void>;
}) {
  const confirm = useConfirm();
  const history = useHistory();
  const [query, setQuery] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [category, setCategory] = useState("");
  const [origin, setOrigin] = useState<MovementOrigin | "">("");
  const [period, setPeriod] = useState<Period>("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [movements, setMovements] = useState<Movement[]>([]);
  const [total, setTotal] = useState(0);
  const [firstNegative, setFirstNegative] = useState<NegativeBalance | null>(null);
  // Un rosso verificato (imposte addebitate dopo, conto davvero scoperto) non si
  // ripropone: vale per quel giorno e quell'importo, e un primo rosso diverso
  // riaccende l'avviso. È una comodità di chi guarda, ricordata dal browser.
  const [acceptedNegative, acceptNegative] = usePersistentPreference<string | null>(
    `account-negative-accepted:${account.id}`, (raw) => raw, (value) => value
  );
  const negativeKey = firstNegative ? `${firstNegative.movement_date}|${firstNegative.balance}` : null;
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const sequence = useRef(0);

  // La ricerca parte quando smetti di scrivere, non a ogni lettera.
  useEffect(() => {
    const timer = window.setTimeout(() => setAppliedQuery(query.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [query]);

  const filters: MovementFilters = { query: appliedQuery, category, origin, ...periodDates(period, from, to) };
  const filterKey = JSON.stringify(filters);
  const badPeriod = invalidPeriod(filters);

  async function load(offset = 0) {
    if (badPeriod) return;
    const ticket = ++sequence.current;
    setLoading(true);
    setError("");
    try {
      const page = await listMovements(account.id, { ...filters, limit: PAGE_SIZE, offset });
      if (ticket !== sequence.current) return;
      setMovements((current) => offset ? [...current, ...page.results] : page.results);
      setTotal(page.total);
      setFirstNegative(page.first_negative ?? null);
    } catch (currentError) {
      if (ticket === sequence.current) setError(errorMessage(currentError));
    } finally {
      if (ticket === sequence.current) setLoading(false);
    }
  }
  useEffect(() => { void load(0); }, [account.id, filterKey, version]);

  async function remove(movement: Movement) {
    const isTransfer = Boolean(movement.transfer_group);
    const ok = await confirm({
      title: isTransfer ? "Elimina giroconto" : "Elimina movimento",
      message: isTransfer
        ? `Vuoi eliminare entrambi i lati di questo giroconto${movement.transfer_account_name ? ` con ${movement.transfer_account_name}` : ""}?`
        : "Vuoi eliminare questo movimento?",
      confirmLabel: "Elimina",
      danger: true
    });
    if (!ok) return;
    try {
      if (isTransfer && movement.transfer_group) await deleteTransfer(movement.transfer_group);
      else await deleteMovement(account.id, movement.id);
      await onChanged(isTransfer ? "Giroconto eliminato." : "Movimento eliminato.");
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }

  function rowMenu(movement: Movement): MenuItem[] {
    const blocked = history.busy || history.stale;
    switch (originOf(movement)) {
      case "transaction":
        return movement.portfolio_id ? [{ label: "Apri l'operazione", icon: "external", hint: movement.portfolio_name ?? undefined, to: `/portfolios/real/${movement.portfolio_id}?tab=transactions` }] : [];
      case "tax":
        return [{ label: "Apri / correggi imposta", icon: "external", to: `/tax?wallet=${movement.tax_wallet_id ?? ""}#settlement-${movement.tax_settlement_id}` }];
      case "transfer":
        return [
          ...(movement.transfer_account_id ? [{ label: `Apri ${movement.transfer_account_name ?? "l'altro conto"}`, icon: "external" as const, to: `/accounts/${movement.transfer_account_id}` }] : []),
          { label: "Elimina giroconto", icon: "x", hint: "entrambi i lati", danger: true, separated: true, disabled: blocked, onSelect: () => void remove(movement) }
        ];
      default:
        return [
          { label: "Modifica movimento", icon: "edit", disabled: blocked, onSelect: () => onEdit(movement) },
          { label: "Elimina", icon: "x", danger: true, separated: true, disabled: blocked, onSelect: () => void remove(movement) }
        ];
    }
  }

  const filtered = ledgerQuery(filters).size > 0;
  return <Card title="Movimenti" className="movements-card" aside={<span>Le righe da operazioni, imposte e giroconti si modificano dalla loro origine</span>}>
    <form className="movement-filters" aria-label="Filtri movimenti" onSubmit={(event) => { event.preventDefault(); setAppliedQuery(query.trim()); }}>
      <label className="field-stack compact-field movement-search">
        <span>Cerca</span>
        <input type="search" maxLength={160} placeholder="Descrizione del movimento" value={query} onChange={(event) => setQuery(event.target.value)} />
      </label>
      <label className="field-stack compact-field">
        <span>Categoria</span>
        <select value={category} onChange={(event) => setCategory(event.target.value)}>
          <option value="">Tutte</option>
          {categories.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
        </select>
      </label>
      <label className="field-stack compact-field">
        <span>Origine</span>
        <select value={origin} onChange={(event) => setOrigin(event.target.value as MovementOrigin | "")}>
          <option value="">Tutte</option>
          {ORIGINS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
        </select>
      </label>
      <label className="field-stack compact-field">
        <span>Periodo</span>
        <select value={period} onChange={(event) => setPeriod(event.target.value as Period)}>
          {PERIODS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
        </select>
      </label>
      {period === "custom" ? <>
        <label className="field-stack compact-field"><span>Dal</span><input type="date" value={from} onChange={(event) => setFrom(event.target.value)} /></label>
        <label className="field-stack compact-field"><span>Al</span><input type="date" value={to} onChange={(event) => setTo(event.target.value)} /></label>
      </> : null}
      {filtered ? <button type="button" className="button button-quiet" onClick={() => {
        setQuery(""); setAppliedQuery(""); setCategory(""); setOrigin(""); setPeriod(""); setFrom(""); setTo("");
      }}>Azzera filtri</button> : null}
      {account.movement_count ? <a className="button" href={movementsExportUrl(account.id, filters)}
        title={filtered ? "Esporta i movimenti che corrispondono ai filtri" : "Esporta tutti i movimenti"}><Icon name="download" />Esporta</a> : null}
    </form>
    {badPeriod ? <p className="error-banner" role="alert">La data iniziale deve precedere o coincidere con quella finale.</p> : null}
    {error ? <div className="error-banner">{error}</div> : null}
    {firstNegative && negativeKey !== acceptedNegative ? <WarnStrip tone="loss" items={[<>
      <b>Saldo negativo.</b> Il {formatDate(firstNegative.movement_date)} il saldo va a {formatCurrency(firstNegative.balance, account.currency)}: un movimento che manca sta in quel giorno o prima. Nello stesso giorno contano prima le entrate.
    </>]} action={<>
      <button type="button" className="link-action" onClick={() => { setPeriod("custom"); setFrom(""); setTo(firstNegative.movement_date); }}>Mostra fino a quel giorno</button>
      <button type="button" className="link-action" title="Nasconde l'avviso finché il primo saldo negativo resta questo" onClick={() => acceptNegative(negativeKey)}>È corretto, non mostrarlo più</button>
    </>} /> : null}

    <div className="table-wrap"><table className="data-table movements-table" aria-busy={loading}>
      <thead><tr>
        <th>Data</th><th>Categoria</th><th>Descrizione</th><th>Origine</th><th className="num">Importo</th><th className="num">Saldo dopo</th><th aria-hidden="true" />
      </tr></thead>
      <tbody>
        {movements.map((movement) => {
          const kind = categoryOf(movement.category, categories);
          return <tr key={movement.id}>
            <td className="figure">{formatDate(movement.movement_date)}</td>
            <td><span className="category-cell"><i className="legend-dot" style={{ background: KIND_COLORS[kind.kind] }} />{kind.label}</span></td>
            <td>
              {movement.description || <span className="muted">—</span>}
              {/* Il lordo compare solo dove c'è stata una ritenuta: altrimenti
                  sarebbe la ripetizione dell'importo. */}
              {movement.tax ? <span className="sub">lordo {formatCurrency(movement.gross, account.currency)} · ritenuta {formatCurrency(movement.tax, account.currency)}</span> : null}
            </td>
            <td><Origin movement={movement} /></td>
            <td className="num"><SignedFigure value={movement.amount} currency={account.currency} /></td>
            <td className={`num${(movement.balance_after ?? 0) < 0 ? " loss" : ""}`}>{formatCurrency(movement.balance_after, account.currency)}</td>
            <td className="row-menu-cell"><MoreMenu label={`Azioni · movimento del ${formatDate(movement.movement_date)}`} items={rowMenu(movement)} /></td>
          </tr>;
        })}
        {!movements.length && !loading ? <tr><td colSpan={7} className="empty-state">
          {filtered ? "Nessun movimento corrisponde ai filtri." : "Nessun movimento registrato: usa «Nuovo movimento» in alto. Il saldo parte dal saldo iniziale e segue i movimenti."}
        </td></tr> : null}
      </tbody>
    </table></div>
    <div className="movements-foot">
      <span className="small muted" role="status">{formatInteger(movements.length)} di {formatInteger(total)} movimenti · dal più recente</span>
      {movements.length < total ? <button type="button" className="button button-small" disabled={loading} onClick={() => void load(movements.length)}>
        Mostra altri {formatInteger(Math.min(PAGE_SIZE, total - movements.length))}
      </button> : null}
    </div>
  </Card>;
}

function Origin({ movement }: { movement: Movement }) {
  switch (originOf(movement)) {
    case "transaction":
      return <span className="origin"><Icon name="link" size={12} />{movement.portfolio_id
        ? <Link to={`/portfolios/real/${movement.portfolio_id}?tab=transactions`}>Operazione · {movement.portfolio_name ?? "portafoglio"}</Link>
        : "Operazione"}</span>;
    case "tax":
      return <span className="origin"><Icon name="link" size={12} />
        <Link to={`/tax?wallet=${movement.tax_wallet_id ?? ""}#settlement-${movement.tax_settlement_id}`}>Imposta{movement.tax_wallet_name ? ` · ${movement.tax_wallet_name}` : ""}</Link>
      </span>;
    case "transfer":
      return <span className="origin"><Icon name="swap" size={12} />Giroconto{movement.transfer_account_id
        ? <> · <Link className="origin-quiet" to={`/accounts/${movement.transfer_account_id}`}>{movement.transfer_account_name}</Link></>
        : null}</span>;
    default:
      return <span className="origin">A mano</span>;
  }
}
