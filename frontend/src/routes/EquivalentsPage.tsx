import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { deleteEquivalentGroup, listEquivalentGroups } from "../api/equivalents";
import { listAllInstrumentCards } from "../api/instruments";
import { useAuth } from "../auth/AuthContext";
import { useConfirm } from "../components/ConfirmDialog";
import PageSkeleton from "../components/PageSkeleton";
import Icon from "../components/ui/Icon";
import { Card, PageHead } from "../components/ui/Layout";
import { MoreMenu } from "../components/ui/Menu";
import { GuideHelp } from "../guide/GuideHelp";
import { useHistoryRefresh } from "../history/HistoryProvider";
import { errorMessage, formatNumber, plural } from "../lib/format";
import type { EquivalentGroup, EquivalentMember } from "../types/equivalents";
import type { InstrumentCardSummary } from "../types/instrument";
import { marketLabel } from "./instruments/model";
import EquivalentPanel from "./models/EquivalentPanel";
import { categoryLabel } from "./models/model";

/** Quanto se ne possiede: "160 quote in Core ETF", "nominale 10.000 in Obbligazioni". */
function holdingText(member: EquivalentMember): string {
  if (!member.holdings.length) return "non lo possiedi";
  const bond = member.instrument_type === "bond";
  return member.holdings.map((holding) => bond
    ? `nominale ${formatNumber(holding.quantity, 0)} in ${holding.portfolio_name}`
    : `${formatNumber(holding.quantity, holding.quantity % 1 ? 3 : 0)} ${holding.quantity === 1 ? "quota" : "quote"} in ${holding.portfolio_name}`).join(", ");
}

/**
 * Strumenti equivalenti: in cima come funzionano, poi i gruppi in card con gli
 * strumenti in ordine di preferenza, quanto ne possiedi e dove, in quali
 * obiettivi conta il gruppo. Nuovo e Modifica nel pannello laterale.
 */
export default function EquivalentsPage() {
  const confirm = useConfirm();
  const { canDelete } = useAuth();
  const [groups, setGroups] = useState<EquivalentGroup[] | null>(null);
  const [cards, setCards] = useState<InstrumentCardSummary[]>([]);
  const [editing, setEditing] = useState<EquivalentGroup | "new" | null>(null);
  const [error, setError] = useState("");
  const [notices, setNotices] = useState<string[]>([]);
  const sequence = useRef(0);

  useHistoryRefresh(() => { void load(); });
  useEffect(() => {
    void load();
    listAllInstrumentCards().then(setCards).catch((currentError) => setError(errorMessage(currentError)));
  }, []);

  async function load() {
    const ticket = ++sequence.current;
    try {
      const list = await listEquivalentGroups();
      if (ticket === sequence.current) { setGroups(list); setError(""); }
    } catch (currentError) {
      if (ticket === sequence.current) setError(errorMessage(currentError));
    }
  }

  async function remove(group: EquivalentGroup) {
    const message = group.targets.length
      ? `Eliminare "${group.name}"? Gli obiettivi ${group.targets.map((target) => `"${target.name}"`).join(", ")} torneranno a vederne gli strumenti separati.`
      : `Eliminare "${group.name}"? I suoi strumenti torneranno separati.`;
    if (!await confirm({ title: "Elimina gruppo", message, confirmLabel: "Elimina gruppo", danger: true })) return;
    setError("");
    setNotices([]);
    try {
      await deleteEquivalentGroup(group.id, group.revision);
      await load();
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }

  if (!groups) {
    return <main className="workspace-page">
      {error ? <div className="error-banner">{error}</div> : <PageSkeleton tiles={3} rows={4} />}
    </main>;
  }

  const cardById = new Map(cards.map((card) => [card.id, card]));
  const memberName = (cardId: string) => cardById.get(cardId)?.canonical_symbol || cardById.get(cardId)?.name || cardId;

  return <main className="workspace-page">
    {editing ? <EquivalentPanel initial={editing === "new" ? undefined : editing} groups={groups} cards={cards}
      onClose={() => setEditing(null)}
      onSaved={async (saved) => { setEditing(null); setNotices(saved.warnings); await load(); }}
      onReload={async () => { const fresh = await listEquivalentGroups(); setGroups(fresh); return fresh; }} /> : null}
    <section className="page-section equivalents-page">
      <div className="page-band full-bleed">
        <PageHead title="Strumenti equivalenti" help={<GuideHelp topic="equivalenti" />}
          meta={<>
            <span>Strumenti diversi che per te sono la stessa posizione</span>
            <span>{plural(groups.length, "gruppo", "gruppi")}</span>
          </>}
          actions={<button type="button" className="button button-primary" onClick={() => { setNotices([]); setEditing("new"); }}>
            <Icon name="plus" />Nuovo gruppo
          </button>} />
      </div>
      {error ? <div className="error-banner" role="alert">{error}</div> : null}
      {notices.map((notice) => <div className="status-banner" role="status" key={notice}>{notice}</div>)}

      <Card title="Come funziona">
        <div className="grid-3 equivalents-rules">
          <p><b>Contano insieme</b> in obiettivi, Posizioni, Pianificazione e piano di ingresso: due ETF MSCI World di gestori diversi sono una riga sola.</p>
          <p><b>Restano separati</b> in operazioni, prezzo medio, plusvalenze e imposte: ogni strumento ha i suoi conti.</p>
          <p><b>Per vendere</b> si propone prima quello in perdita o meno tassato; <b>per comprare</b> l'ultimo acquistato, altrimenti il primo dell'elenco.</p>
        </div>
        <p className="note">Esempio: IWDA comprato a 80 e SWDA comprato a 120, entrambi a 100 oggi. L'obiettivo chiede 2.000 € in meno sul gruppo: si vende prima SWDA, che è in perdita e non genera imposte.</p>
      </Card>

      <div className="eq-cards">
        {groups.map((group) => {
          const blocking = group.targets.filter((target) => !target.via_card_id);
          return <section className="card eq-card" key={group.id} aria-label={`Gruppo ${group.name}`}>
            <div className="card-head">
              <h2>{group.name}</h2>
              <div className="card-aside">
                <span className="small muted">{plural(group.members.length, "strumento", "strumenti")}</span>
                <MoreMenu label={`Azioni · ${group.name}`} items={[
                  { label: "Modifica nome e strumenti", icon: "edit", onSelect: () => { setNotices([]); setEditing(group); } },
                  ...(canDelete ? [{
                    label: "Elimina gruppo", danger: true, separated: true, disabled: blocking.length > 0,
                    hint: blocking.length ? `prima va tolto da ${blocking.map((target) => target.name).join(", ")}` : "gli obiettivi tornano a vedere gli strumenti separati",
                    onSelect: () => void remove(group),
                  }] : []),
                ]} />
              </div>
            </div>
            <ol className="eq-members">
              {group.members.map((member, index) => {
                const card = cardById.get(member.card_id);
                return <li key={member.card_id}>
                  <span className="eq-order">{index + 1}</span>
                  <span>
                    <Link className="row-name" to={`/instruments/${member.card_id}`}>
                      {card?.canonical_symbol ? <b>{card.canonical_symbol} </b> : null}{member.name ?? member.card_id}
                    </Link>
                    <span className="sub">{card ? marketLabel(card) : member.isin ?? ""}</span>
                  </span>
                  <span className={`small${member.holdings.length ? "" : " muted"}`}>{holdingText(member)}</span>
                </li>;
              })}
            </ol>
            <div className="eq-uses small muted">
              {group.targets.length ? group.targets.map((target) => <div key={target.id}>
                Nell'obiettivo <Link to={`/models/targets/${target.id}`}><b>{target.name}</b></Link>
                {target.category_id && target.weight_pct != null
                  ? `: ${formatNumber(target.weight_pct, target.weight_pct % 1 ? 1 : 0)} % ${target.category_id === "leveraged" ? "della quota a leva" : `in ${categoryLabel(target.category_id)}`}`
                  : null}
                {target.via_card_id ? `, tramite ${memberName(target.via_card_id)}` : null}
              </div>) : "In nessun obiettivo"}
            </div>
          </section>;
        })}
        <button type="button" className="new-card" onClick={() => { setNotices([]); setEditing("new"); }}>
          <Icon name="plus" size={20} />
          <span>Nuovo gruppo</span>
          <span className="small">Almeno due strumenti, uno strumento in un gruppo solo</span>
        </button>
      </div>
    </section>
  </main>;
}
