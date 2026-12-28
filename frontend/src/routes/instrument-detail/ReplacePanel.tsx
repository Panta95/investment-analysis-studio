import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

import { request } from "../../api/http";
import { listInstrumentCards } from "../../api/instruments";
import type { CardUsageData } from "../../components/CardLifecycle";
import { Pill } from "../../components/ui/Pill";
import SidePanel from "../../components/ui/SidePanel";
import { errorMessage, formatCurrency, formatDate, formatNumber, formatPercent } from "../../lib/format";
import type { InstrumentCardSummary } from "../../types/instrument";
import { marketLabel } from "../instruments/model";

interface ReplacementPreview {
  preview_token: string; can_confirm: boolean; conflicts: string[]; warnings: string[]; usage: CardUsageData;
  positions: { portfolio_id: string; card_id: string; shares?: number; weight_pct?: number; enabled: boolean }[];
  impacts: { portfolio_id: string; name: string; as_of: string; history_preserved: boolean;
    before?: { twr_index?: number; value_eur?: number }; after?: { twr_index?: number; value_eur?: number } }[];
  comparison: { policy: string; reasons: string[]; common_dates: number; median_difference_pct?: number;
    effective_date: string; old: { start?: string; end?: string; count: number }; new: { start?: string; end?: string; count: number } };
}

const KINDS: Record<string, string> = { real: "Portafoglio", model: "Portafoglio modello", benchmark: "Benchmark", target: "Modello",
  watchlist: "Analisi salvata", category: "Classificazione", preference: "Listing preferito" };

const listingName = (card: InstrumentCardSummary) =>
  [card.canonical_symbol || card.yahoo_symbol || card.name, marketLabel(card), card.currency].filter(Boolean).join(" · ");

const span = (range: { start?: string; end?: string; count: number }) =>
  range.start ? `${formatDate(range.start)} – ${formatDate(range.end)}` : "nessun prezzo";

/**
 * Sostituisci nei miei utilizzi: sceglie un listing presente con lo stesso ISIN e
 * la stessa valuta e mostra subito l'anteprima (utilizzi che passano, confronto
 * degli storici, effetto sui portafogli). La vecchia scheda resta; la
 * sostituzione si annulla dalla Cronologia finché i dati non cambiano.
 */
export default function ReplacePanel({ card, initialTarget, onClose }: {
  card: InstrumentCardSummary;
  initialTarget?: string;
  onClose: () => void;
}) {
  const navigate = useNavigate();
  const [candidates, setCandidates] = useState<InstrumentCardSummary[] | null>(null);
  const [target, setTarget] = useState(initialTarget ?? "");
  const [preview, setPreview] = useState<ReplacementPreview | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let current = true;
    listInstrumentCards({ query: card.isin || undefined, limit: 200 }).then((page) => {
      if (!current) return;
      const found = page.results.filter((other) => other.id !== card.id && other.isin === card.isin && other.currency === card.currency);
      setCandidates(found);
      setTarget((value) => value || found[0]?.id || "");
    }).catch((reason) => { if (current) setError(errorMessage(reason)); });
    return () => { current = false; };
  }, [card.id, card.isin, card.currency]);

  useEffect(() => {
    setPreview(null);
    if (!target) return;
    let current = true;
    setBusy(true); setError("");
    request<ReplacementPreview>(`/api/cards/${card.id}/replacement-preview`, { method: "POST", body: JSON.stringify({ target_id: target }) })
      .then((value) => { if (current) setPreview(value); })
      .catch((reason) => { if (current) setError(errorMessage(reason)); })
      .finally(() => { if (current) setBusy(false); });
    return () => { current = false; };
  }, [card.id, target]);

  async function confirm() {
    if (!preview?.can_confirm) return;
    setBusy(true); setError("");
    try {
      await request(`/api/cards/${card.id}/replacement`, { method: "POST", body: JSON.stringify({ preview_token: preview.preview_token }) });
      navigate(`/instruments/${target}`);
    } catch (reason) { setError(errorMessage(reason)); setPreview(null); }
    finally { setBusy(false); }
  }

  const chosen = candidates?.find((item) => item.id === target);
  const uses = preview?.usage.uses.filter((use) => !["history", "replacement", "note", "run", "import", "mapping", "project"].includes(use.kind)) ?? [];

  return <SidePanel title="Sostituisci nei miei utilizzi" onClose={onClose} wide>
    <div className="panel-form replace-panel">
      <label className="field-stack compact-field"><span>Listing di destinazione</span>
        <select value={target} disabled={busy || !candidates?.length} onChange={(event) => setTarget(event.target.value)}>
          {!candidates?.length ? <option value="">Nessun listing compatibile</option> : null}
          {candidates?.map((item) => <option key={item.id} value={item.id}>{listingName(item)}</option>)}
        </select>
        <small>Solo listing presenti in archivio, con lo stesso ISIN e la stessa valuta</small>
      </label>
      {candidates && !candidates.length ? <p className="small muted">Aggiungi prima una scheda con lo stesso ISIN in {card.currency}: la trovi
        in "Altri listing dello stesso ISIN".</p> : null}
      {error ? <div className="error-banner" role="alert">{error}</div> : null}
      {busy && !preview ? <p className="small muted" role="status">Preparo l'anteprima…</p> : null}
      {preview ? <div className="replace-preview" aria-live="polite">
        <div className="recap">
          <div><b>Passano a {chosen ? chosen.canonical_symbol || chosen.yahoo_symbol || chosen.name : "il nuovo listing"}</b><span /></div>
          {uses.length ? uses.map((use, index) => {
            const position = preview.positions.find((item) => item.portfolio_id === use.id && item.card_id === target);
            return <div key={`${use.kind}-${use.id}-${index}`}><span className="muted">{KINDS[use.kind] ?? use.kind} {use.name}</span>
              <span>{position ? position.shares != null ? `${formatNumber(position.shares)} quote` : formatPercent(position.weight_pct ?? 0) : ""}
                {use.transaction_count != null ? `${position ? " · " : ""}${use.transaction_count} operazioni` : ""}
                {position && !position.enabled ? " · disabilitata" : ""}</span></div>;
          }) : <div><span className="muted">Nessun tuo utilizzo da spostare</span><span /></div>}
        </div>
        <div className="recap">
          <div><b>Storico dei prezzi</b>{preview.comparison.policy === "new_history"
            ? <Pill tone="measured">usa il nuovo</Pill> : <Pill tone="estimate">conserva il passato</Pill>}</div>
          <div><span className="muted">{card.canonical_symbol || card.yahoo_symbol || "Questa scheda"}</span><span className="figure">{span(preview.comparison.old)}</span></div>
          <div><span className="muted">{chosen?.canonical_symbol || chosen?.yahoo_symbol || "Nuovo listing"}</span><span className="figure">{span(preview.comparison.new)}</span></div>
          <div><span className="muted">Sedute in comune · scarto mediano</span><span className="figure">{formatNumber(preview.comparison.common_dates, 0)}
            {preview.comparison.median_difference_pct != null ? ` · ${formatPercent(preview.comparison.median_difference_pct)}` : ""}</span></div>
        </div>
        {preview.impacts.map((impact) => <div className="recap" key={impact.portfolio_id}>
          <div><b>Effetto su {impact.name}</b><span className="muted small">al {formatDate(impact.as_of)}</span></div>
          <div><span className="muted">Rendimento TWR</span><span className="figure">{impact.history_preserved ? "storico conservato"
            : impact.before?.twr_index != null && impact.after?.twr_index != null
              ? `${formatPercent(impact.before.twr_index - 100)} → ${formatPercent(impact.after.twr_index - 100)}` : "non confrontabile"}</span></div>
          <div><span className="muted">Valore</span><span className="figure">{impact.before?.value_eur != null && impact.after?.value_eur != null
            ? `${formatCurrency(impact.before.value_eur)} → ${formatCurrency(impact.after.value_eur)}` : "non confrontabile"}</span></div>
        </div>)}
        {[...preview.comparison.reasons, ...preview.warnings, ...preview.conflicts].map((text, index) =>
          <p className="small warn-text" key={index}>{text}</p>)}
        <p className="small muted">Eseguiti e movimenti conservano importi e identificativi. La vecchia scheda resta; la sostituzione si
          annulla dalla Cronologia finché i dati non cambiano.</p>
      </div> : null}
      <div className="panel-form-actions">
        <button type="button" className="button button-primary" disabled={busy || !preview?.can_confirm} onClick={() => void confirm()}>Conferma sostituzione</button>
        <button type="button" className="button button-quiet" onClick={onClose}>Annulla</button>
      </div>
    </div>
  </SidePanel>;
}
