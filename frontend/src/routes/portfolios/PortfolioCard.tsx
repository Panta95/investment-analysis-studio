import { Link } from "react-router-dom";

import { transactionsExportUrl } from "../../api/transactions";
import { DeltaChip, SignedFigure } from "../../components/ui/Figure";
import Icon from "../../components/ui/Icon";
import { MoreMenu, type MenuItem } from "../../components/ui/Menu";
import Spark from "../../components/ui/Spark";
import { formatCurrency, formatDate, formatPercent, plural } from "../../lib/format";
import type { RealPortfolioCard } from "../../types/portfolio";
import { lastOperation, shortDate, todoLines, type TodoAction } from "./model";

/**
 * Un portafoglio come card di lavoro: chi è (conto, obiettivo, da quando), quanto
 * vale e com'è andato in un anno, e soprattutto che cosa c'è da fare, ciascuna
 * voce con il suo pulsante. In fondo le scorciatoie per importare e registrare.
 */
export default function PortfolioCard({ card, color, refreshing, onRefresh, onEdit, onDelete }: {
  card: RealPortfolioCard;
  color: string;
  /** Un aggiornamento di questo portafoglio è in corso. */
  refreshing: boolean;
  onRefresh: (kind: "prices" | "holdings") => void;
  onEdit: () => void;
  /** Assente se l'utente non può eliminare. */
  onDelete?: () => void;
}) {
  const href = `/portfolios/real/${card.id}`;
  const lines = todoLines(card);
  const year = card.one_year;
  const last = lastOperation(card);
  const menu: MenuItem[] = [
    { label: "Apri il portafoglio", to: href },
    { label: "Modifica nome e descrizione", onSelect: onEdit },
    { label: "Esporta le operazioni", hint: "CSV", disabled: !card.transaction_count, onSelect: () => { window.location.href = transactionsExportUrl(card.id); } },
    ...(onDelete ? [{ label: "Elimina portafoglio", danger: true, separated: true, onSelect: onDelete,
      hint: card.transaction_count ? `con ${plural(card.transaction_count, "operazione", "operazioni")}` : undefined } satisfies MenuItem] : []),
  ];

  const action = (item: TodoAction, lead: string) => "to" in item
    ? <Link className="button button-small" to={item.to} aria-label={`${item.label}: ${lead}`}>{item.label}</Link>
    : <button className="button button-small" type="button" disabled={refreshing} onClick={() => onRefresh(item.refresh)}
      aria-label={`${item.label}: ${lead}`}>{refreshing ? "Aggiornamento…" : item.label}</button>;

  return <article className="card pf-card" aria-labelledby={`pf-${card.id}`}>
    <div className="pf-stripe" style={{ background: color }} />
    <div className="pf-in">
      <div className="pf-top">
        <div>
          <h2 id={`pf-${card.id}`}><Link to={href}>{card.name}</Link></h2>
          <div className="pf-sub">
            {card.account_name ? <span>su <Link to={`/accounts/${card.account_id}`}>{card.account_name}</Link></span> : null}
            {card.target ? <span>obiettivo <Link to={card.target.kind === "categories" ? `/models/targets/${card.target.id}` : `/models/${card.target.id}`}>{card.target.name ?? "senza nome"}</Link></span>
              : <span className="pf-warn">senza obiettivo</span>}
            {card.start_date ? <span>dal {formatDate(card.start_date)}</span> : <span>nessuna operazione</span>}
          </div>
        </div>
        <MoreMenu items={menu} label={`Azioni su ${card.name}`} />
      </div>
      <div className="pf-figs">
        <div className="pf-val">
          <span className="label">Valore</span>
          <span className="figure figure-xl">{formatCurrency(card.market_value ?? (card.position_count ? null : 0))}</span>
          {card.position_count ? <div className="pf-line">
            <DeltaChip value={card.unrealized_pnl_pct} />
            <SignedFigure value={card.unrealized_pnl} />
            <span className="muted">non realizzato</span>
          </div> : null}
          <div className="pf-line muted">
            <span>TIR <b className="figure pf-strong">{formatPercent(card.xirr_pct)}</b></span>
            <span>carico <span className="figure">{formatCurrency(card.cost_basis)}</span></span>
          </div>
        </div>
        {year.spark.length > 1 ? <div className="pf-spark">
          <Spark values={year.spark} area label={`Andamento ${year.since ? `dal ${shortDate(year.since)}` : "dell'ultimo anno"}`} />
          <small>{year.since ? `dal ${shortDate(year.since)}` : "un anno"} <SignedFigure value={year.return_pct} kind="percent" /></small>
        </div> : null}
      </div>
    </div>
    <div className="pf-work">
      <div className="pf-work-head"><span className="label">Da fare</span>{lines.length ? <span className="count-badge">{lines.length}</span> : null}</div>
      {lines.length ? lines.map((item) => <div key={item.key} className={`pf-item pf-item-${item.tone}`}>
        <Icon name={item.tone === "info" ? "help" : "warn"} size={16} />
        <span className="pf-item-text"><b>{item.lead}</b>{item.title ? `: ${item.title}` : ""}{item.detail ? <small>{item.detail}</small> : null}</span>
        {action(item.action, item.lead)}
      </div>) : <div className="pf-item pf-item-ok">
        <Icon name="ok" size={16} />
        <span className="pf-item-text">Tutto in ordine<small>Prezzi aggiornati, niente da registrare{card.target?.name ? `, in banda con l'obiettivo ${card.target.name}` : ""}</small></span>
        <span />
      </div>}
    </div>
    <div className="pf-foot">
      <span>{plural(card.position_count, "strumento", "strumenti")} · {plural(card.transaction_count, "operazione", "operazioni")}
        {last ? <small>ultima: {last}</small> : null}</span>
      <span className="pf-foot-actions">
        <Link className="button button-small button-quiet" to={`${href}/imports`}><Icon name="upload" size={12} />Importa</Link>
        <Link className="button button-small" to={`${href}?tab=transactions&new=1`}><Icon name="plus" size={12} />Operazione</Link>
      </span>
    </div>
  </article>;
}
