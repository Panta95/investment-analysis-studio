import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { deletePortfolioGroup, getWealthOverview, listPortfolioGroups } from "../api/wealth";
import { useAuth } from "../auth/AuthContext";
import { useConfirm } from "../components/ConfirmDialog";
import PageSkeleton from "../components/PageSkeleton";
import { portfolioColor } from "../components/WealthView";
import { DeltaChip, SignedFigure } from "../components/ui/Figure";
import Icon from "../components/ui/Icon";
import { PageHead } from "../components/ui/Layout";
import { MoreMenu } from "../components/ui/Menu";
import StackBar from "../components/ui/StackBar";
import { GuideHelp } from "../guide/GuideHelp";
import { useHistoryRefresh } from "../history/HistoryProvider";
import { errorMessage, formatCurrency, plural } from "../lib/format";
import type { PortfolioGroup, WealthOverview, WealthPortfolioItem } from "../types/wealth";
import GroupEditor from "./groups/GroupEditor";

/** Un gruppo letto dalla panoramica: i suoi portafogli con il loro valore e la
 *  liquidità intera dei conti a cui si appoggiano, come fa il backend. */
interface GroupFigures {
  members: WealthPortfolioItem[];
  value: number | null;
  unrealized: number | null;
  unrealizedPct: number | null;
  accounts: number;
  withCash: number | null;
}

function figuresOf(group: PortfolioGroup, overview: WealthOverview): GroupFigures {
  const members = overview.portfolios.filter((portfolio) => group.member_ids.includes(portfolio.portfolio_id));
  const value = members.some((portfolio) => portfolio.market_value == null)
    ? null
    : members.reduce((sum, portfolio) => sum + (portfolio.market_value ?? 0), 0);
  const unrealized = members.some((portfolio) => portfolio.unrealized_pnl == null)
    ? null
    : members.reduce((sum, portfolio) => sum + (portfolio.unrealized_pnl ?? 0), 0);
  const cost = members.reduce((sum, portfolio) => sum + portfolio.cost_basis, 0);
  const accountIds = new Set(members.map((portfolio) => portfolio.account_id).filter(Boolean));
  const cash = overview.accounts
    .filter((account) => accountIds.has(account.id))
    .reduce((sum, account) => sum + (account.balance_eur ?? 0), 0);
  return {
    members,
    value,
    unrealized,
    unrealizedPct: unrealized != null && cost > 0 ? (unrealized / cost) * 100 : null,
    accounts: accountIds.size,
    withCash: value == null ? null : value + cash,
  };
}

export default function GroupsPage() {
  const confirm = useConfirm();
  const navigate = useNavigate();
  const { canDelete } = useAuth();
  const [groups, setGroups] = useState<PortfolioGroup[] | null>(null);
  const [overview, setOverview] = useState<WealthOverview | null>(null);
  // undefined = chiuso, null = gruppo nuovo.
  const [editing, setEditing] = useState<PortfolioGroup | null | undefined>(undefined);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  const listSequence = useRef(0);
  useHistoryRefresh(() => { void load(); });
  useEffect(() => { void load(); }, []);

  async function load() {
    const ticket = ++listSequence.current;
    setError("");
    try {
      const [items, wealth] = await Promise.all([listPortfolioGroups(), getWealthOverview(true, true, false)]);
      if (ticket !== listSequence.current) return;
      setGroups(items.results);
      setOverview(wealth);
    } catch (currentError) {
      if (ticket === listSequence.current) setError(errorMessage(currentError));
    }
  }

  async function remove(group: PortfolioGroup) {
    const ok = await confirm({
      title: "Eliminare il gruppo?",
      message: `"${group.name}" verrà eliminato. I portafogli restano intatti.`,
      confirmLabel: "Elimina",
      danger: true
    });
    if (!ok) return;
    setMessage("");
    try {
      await deletePortfolioGroup(group.id);
      await load();
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }

  return (
    <main className="workspace-page">
      <section className="page-section">
        <div className="page-band full-bleed">
          <PageHead
            title="Gruppi"
            help={<GuideHelp topic="patrimonio" />}
            meta={<span>Più portafogli, anche su conti diversi, letti come uno solo. Un portafoglio può stare in più gruppi.</span>}
            actions={<button type="button" className="button button-primary" onClick={() => { setMessage(""); setEditing(null); }}>
              <Icon name="plus" />Nuovo gruppo
            </button>}
          />
        </div>

        {error ? <div className="error-banner">{error}</div> : null}
        {message ? <div className="status-banner">{message}</div> : null}

        {groups && overview ? <div className="group-cards">
          {groups.map((group) => {
            const figures = figuresOf(group, overview);
            return <article key={group.id} className="card group-card clickable-card" onClick={(event) => {
              if (!(event.target as HTMLElement).closest("a, button, .popover")) navigate(`/groups/${group.id}`);
            }}>
              <div className="group-card-head">
                <div>
                  <h2><Link className="row-name" to={`/groups/${group.id}`}>{group.name}</Link></h2>
                  {group.description ? <span className="small muted">{group.description}</span> : null}
                </div>
                <MoreMenu label={`Azioni sul gruppo ${group.name}`} items={[
                  { label: "Modifica portafogli e nome", icon: "edit", onSelect: () => { setMessage(""); setEditing(group); } },
                  ...(canDelete ? [{ label: "Elimina gruppo", icon: "x" as const, hint: "i portafogli restano", danger: true, separated: true, onSelect: () => void remove(group) }] : []),
                ]} />
              </div>
              <div className="group-card-figures">
                <span className="figure figure-xl">{formatCurrency(figures.value)}</span>
                <DeltaChip value={figures.unrealizedPct} />
                <span className="small muted">non realizzato <SignedFigure value={figures.unrealized} /></span>
              </div>
              {figures.members.length > 1 ? <StackBar label="Portafogli del gruppo" legend="none" parts={figures.members.map((portfolio, index) => ({
                key: portfolio.portfolio_id, label: portfolio.name, value: portfolio.market_value ?? 0, color: portfolioColor(portfolio.color_index ?? index),
              }))} /> : null}
              <ul className="group-card-members">
                {figures.members.map((portfolio, index) => <li key={portfolio.portfolio_id}>
                  <i className="legend-dot" style={{ background: portfolioColor(portfolio.color_index ?? index) }} />
                  <span>{portfolio.name}{portfolio.account_name ? <span className="muted"> · {portfolio.account_name}</span> : null}</span>
                  <span className="figure">{formatCurrency(portfolio.market_value)}</span>
                </li>)}
              </ul>
              <div className="group-card-foot">
                <span>{plural(figures.members.length, "portafoglio", "portafogli")} su {plural(figures.accounts, "conto", "conti")}</span>
                {figures.accounts ? <span>con la liquidità dei conti <b className="figure">{formatCurrency(figures.withCash)}</b></span> : null}
              </div>
            </article>;
          })}
          <button type="button" className="new-card" onClick={() => { setMessage(""); setEditing(null); }}>
            <Icon name="plus" size={20} />
            <span>Nuovo gruppo</span>
            <span className="small">Scegli i portafogli da riunire</span>
          </button>
        </div> : error ? null : <PageSkeleton tiles={3} rows={0} />}

        {editing !== undefined ? <GroupEditor group={editing} onClose={() => setEditing(undefined)} onSaved={async () => {
          setMessage(editing ? "Gruppo aggiornato." : "Gruppo creato.");
          setEditing(undefined);
          await load();
        }} /> : null}
      </section>
    </main>
  );
}
