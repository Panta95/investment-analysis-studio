import { useState } from "react";

import { saveCmaMapping } from "../../api/construction";
import Icon from "../../components/ui/Icon";
import SidePanel from "../../components/ui/SidePanel";
import { errorMessage, formatNumber, formatPercent } from "../../lib/format";
import type { CmaEdition, CmaMapping, ExposureWeight } from "../../types/construction";
import type { InstrumentCardSummary } from "../../types/instrument";
import { investable } from "./model";
import NumberInput from "./NumberInput";

/**
 * L'associazione di uno strumento alle classi CMA, nel pannello laterale: una
 * o più classi con la quota, il costo annuo, l'oro fisico e la conferma. È
 * personale e vale in tutti i progetti con la stessa edizione.
 */
export default function MappingPanel({ edition, card, previous, onSaved, onClose }: {
  edition: CmaEdition;
  card: InstrumentCardSummary;
  previous?: CmaMapping;
  onSaved: (mapping: CmaMapping) => void;
  onClose: () => void;
}) {
  const assets = investable(edition);
  const [exposures, setExposures] = useState<ExposureWeight[]>(previous?.exposures ?? [{ asset_id: assets[0]?.id ?? "", weight_pct: 100 }]);
  const [cost, setCost] = useState<number | null>(previous?.annual_cost_pct ?? null);
  const [gold, setGold] = useState(previous?.gold_tracker ?? false);
  const [notes, setNotes] = useState(previous?.notes ?? "");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const total = exposures.reduce((sum, exposure) => sum + exposure.weight_pct, 0);
  const complete = Math.abs(total - 100) < 1e-6;
  const duplicated = new Set(exposures.map((exposure) => exposure.asset_id)).size !== exposures.length;
  const name = card.name ?? card.id;
  const ter = card.expense_ratio != null ? formatPercent(card.expense_ratio * 100) : null;

  function patch(index: number, change: Partial<ExposureWeight>) {
    setExposures((rows) => rows.map((row, position) => position === index ? { ...row, ...change } : row));
  }

  async function save() {
    setBusy(true); setError("");
    try {
      onSaved(await saveCmaMapping({
        edition_id: edition.id, card_id: card.id, exposures, annual_cost_pct: cost, gold_tracker: gold, notes,
        confirmed: true, expected_revision: previous?.revision ?? 0,
      }));
    } catch (currentError) { setError(errorMessage(currentError)); } finally { setBusy(false); }
  }

  return <SidePanel title="Associazione dello strumento" onClose={onClose} footer={<>
    <button type="button" className="button button-primary" disabled={busy || !confirmed || !complete || duplicated} onClick={() => void save()}>Conserva associazione</button>
    <button type="button" className="button button-quiet" onClick={onClose}>Annulla</button>
  </>}>
    <div className="panel-form">
      <div className="recap">
        <b>{card.canonical_symbol ? `${card.canonical_symbol} · ` : ""}{name}</b>
        <span className="small muted">{previous ? `versione ${previous.revision}, ` : ""}associazione personale, vale in tutti i tuoi progetti con {edition.name}</span>
      </div>
      <table className="data-table data-table-compact lab-exposures">
        <thead><tr><th>Classe di attivo</th><th className="num">Quota</th><th aria-label="Azioni" /></tr></thead>
        <tbody>
          {exposures.map((exposure, index) => <tr key={index}>
            <td><select aria-label={`Classe ${index + 1}`} value={exposure.asset_id} onChange={(event) => patch(index, { asset_id: event.target.value })}>
              {assets.map((asset) => <option key={asset.id} value={asset.id}>{asset.name}</option>)}
            </select>
            <div className="sub">{assets.find((asset) => asset.id === exposure.asset_id)?.hedging}</div></td>
            <td className="num inputs"><NumberInput aria-label={`Quota della classe ${index + 1} (%)`} value={exposure.weight_pct}
              onValue={(value) => patch(index, { weight_pct: value ?? 0 })} /><span className="unit">%</span></td>
            <td><button type="button" className="icon-button" aria-label={`Togli la classe ${index + 1}`} title="Togli" disabled={exposures.length === 1}
              onClick={() => setExposures((rows) => rows.filter((_, position) => position !== index))}><Icon name="close" /></button></td>
          </tr>)}
        </tbody>
        <tfoot><tr className="total-row"><td>Totale</td><td className={`num figure${complete ? "" : " warn-text"}`}>{formatNumber(total, 1)} %</td><td /></tr></tfoot>
      </table>
      {duplicated ? <p className="warn-text small">La stessa classe compare due volte: unisci le quote.</p> : null}
      <button type="button" className="link-action add-line" disabled={exposures.length >= 20}
        onClick={() => setExposures((rows) => [...rows, { asset_id: assets.find((asset) => !rows.some((row) => row.asset_id === asset.id))?.id ?? assets[0].id, weight_pct: 0 }])}>
        <Icon name="plus" size={12} />Un'altra classe, per un fondo multi-asset
      </button>
      <label className="field-stack">Costo annuo (%)
        <NumberInput value={cost} onValue={setCost} placeholder={ter ? `vuoto: TER della scheda, ${ter}` : "vuoto: costo non considerato"} />
        <small>{ter ? "Vuoto vale il TER della scheda; scrivilo per correggerlo." : "La scheda non ha il TER: senza un valore il costo non entra nel calcolo."}</small>
      </label>
      <label className="check-line"><input type="checkbox" checked={gold} onChange={(event) => setGold(event.target.checked)} />
        Replica l'oro senza leva e senza payoff strutturato</label>
      <label className="field-stack">Approssimazioni e motivazione
        <textarea maxLength={2000} rows={3} value={notes} onChange={(event) => setNotes(event.target.value)} /></label>
      <label className="check-line"><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />
        Ho verificato benchmark, copertura del cambio e assenza di leva</label>
      <p className="small muted">La quotazione in euro non è una copertura del cambio. Uno strumento a leva o un certificato strutturato non si associa.</p>
      {error ? <div className="error-banner" role="alert">{error}</div> : null}
    </div>
  </SidePanel>;
}
