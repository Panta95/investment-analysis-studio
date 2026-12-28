import { useState, type FormEvent } from "react";

import { clearCardExposure, saveCardExposure } from "../../api/instruments";
import DecimalField from "../../components/DecimalField";
import LeverageBars from "../../components/LeverageBars";
import TextField from "../../components/TextField";
import Icon from "../../components/ui/Icon";
import { Card } from "../../components/ui/Layout";
import SidePanel, { PanelFormActions } from "../../components/ui/SidePanel";
import { ASSET_CLASS_COLORS } from "../../lib/assetAllocation";
import { errorMessage, formatDate, formatNumber, formatPercent, formatWeight } from "../../lib/format";
import { optionalDecimal } from "../../lib/transactionEntry";
import { EXPOSURE_FIELDS, type ExposureField, type InstrumentCardDetail } from "../../types/instrument";

/** Etichette uguali a quelle del portafoglio (_ASSET_CLASS_LABELS del backend). */
const LABELS: Record<string, string> = {
  equity: "Azionario",
  bond: "Obbligazionario",
  cash: "Liquidità",
  gold: "Oro",
  commodity: "Materie prime",
  other: "Altro",
  not_classified: "Non classificato"
};

const COLORS: Record<string, string> = {
  ...ASSET_CLASS_COLORS,
  Oro: "var(--chart-8)",
  "Materie prime": "var(--chart-6)",
};

type Draft = Record<ExposureField, string> & { notes: string };

function draftFrom(card: InstrumentCardDetail): Draft {
  const source = card.exposure_override ?? card.exposure?.shares ?? {};
  const draft = { notes: card.exposure_override?.notes ?? "" } as Draft;
  for (const field of EXPOSURE_FIELDS) {
    const value = Number((source as Record<string, unknown>)[field] ?? 0);
    draft[field] = value ? formatNumber(value, 2) : "";
  }
  return draft;
}

/**
 * Esposizione per classe: quanto espone lo strumento, distinto da quanto vale.
 * Una barra a pila senza leva; con la leva le barre del finanziamento (per NTSG
 * 90 % azioni, 60 % Treasury, −50 % di finanziamento). La ripartizione scritta a
 * mano vince su quella del fondo e gli aggiornamenti della composizione non la
 * toccano.
 */
export default function InstrumentExposure({ card, isAdmin, onCardChange }: {
  card: InstrumentCardDetail;
  isAdmin: boolean;
  onCardChange: (card: InstrumentCardDetail) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const exposure = card.exposure;
  const positive = exposure
    ? Object.entries(exposure.shares).filter(([, value]) => value >= 0.05)
      .map(([key, value]) => ({ label: LABELS[key] ?? key, weight: value }))
    : [];
  const source = exposure
    ? exposure.source === "manual" ? "scritta a mano" : `dal fondo${exposure.as_of ? `, al ${formatDate(String(exposure.as_of).slice(0, 10))}` : ""}`
    : "nessuna ripartizione";

  async function restore() {
    setBusy(true); setError("");
    try { onCardChange(await clearCardExposure(card.id)); }
    catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }

  return <Card title="Esposizione per classe" aside={<>
    <span>{source}{exposure ? exposure.leveraged ? ` · a leva ${formatNumber(exposure.leverage, 2)}×` : " · senza leva: espone quanto vale" : ""}</span>
    {isAdmin && card.exposure_override ? <button type="button" className="button button-small button-quiet" disabled={busy}
      onClick={() => void restore()}>Torna a quella del fondo</button> : null}
    {isAdmin ? <button type="button" className="button button-small" onClick={() => setEditing(true)}>
      <Icon name="edit" />Scrivi a mano</button> : null}
  </>}>
    {exposure?.leveraged ? <LeverageBars title="" items={positive} financing={exposure.financing_pct} colorByLabel={COLORS} />
      : positive.length ? <>
        <div className="stack-bar" role="img" aria-label={positive.map((item) => `${item.label} ${formatWeight(item.weight)}`).join(", ")}>
          {positive.map((item) => <span key={item.label} style={{ width: `${item.weight}%`, background: COLORS[item.label] ?? "var(--muted)" }} />)}
        </div>
        <div className="legend">
          {positive.map((item) => <span key={item.label}><i className="legend-dot" style={{ background: COLORS[item.label] ?? "var(--muted)" }} />
            {item.label}<b className="figure">{formatPercent(item.weight, 1)}</b></span>)}
        </div>
      </> : <p className="empty-state">Aggiorna la composizione per leggere la ripartizione del fondo, oppure scrivila a mano.</p>}
    {card.exposure_override?.notes ? <p className="chart-note">Fonte: {card.exposure_override.notes}</p> : null}
    <p className="chart-note">La ripartizione scritta a mano vince su quella del fondo e serve per gli strumenti a leva (per esempio
      90 % azioni, 60 % obbligazioni, −50 % finanziamento). Gli aggiornamenti della composizione non la toccano.</p>
    {error ? <div className="error-banner">{error}</div> : null}
    {editing ? <ExposurePanel card={card} onClose={() => setEditing(false)}
      onSaved={(updated) => { setEditing(false); onCardChange(updated); }} /> : null}
  </Card>;
}

function ExposurePanel({ card, onClose, onSaved }: {
  card: InstrumentCardDetail;
  onClose: () => void;
  onSaved: (card: InstrumentCardDetail) => void;
}) {
  const [draft, setDraft] = useState<Draft>(() => draftFrom(card));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const values = EXPOSURE_FIELDS.map((field) => optionalDecimal(draft[field]));
  const valid = values.every((value) => Number.isFinite(value));
  const net = values.reduce((sum, value) => sum + value, 0);
  const gross = values.filter((value) => value > 0).reduce((sum, value) => sum + value, 0);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!valid) { setError("Inserisci numeri, con la virgola per i decimali."); return; }
    setSaving(true); setError("");
    try {
      const payload = Object.fromEntries(EXPOSURE_FIELDS.map((field, index) => [field, values[index]]));
      onSaved(await saveCardExposure(card.id, { ...payload, notes: draft.notes.trim() || null }));
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setSaving(false); }
  }

  return <SidePanel title="Esposizione per classe" onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit}>
      <p className="small muted">Percentuali del controvalore. Per uno strumento a leva la liquidità è negativa; al netto le quote
        sommano a 100.</p>
      <div className="form-grid">
        {EXPOSURE_FIELDS.map((field) => <DecimalField key={field} label={LABELS[field]} name={`exposure-${field}`}
          value={draft[field]} onChange={(value) => setDraft({ ...draft, [field]: value })}><span className="money-unit">%</span></DecimalField>)}
        <TextField label="Fonte (KID, factsheet…)" value={draft.notes} onChange={(notes) => setDraft({ ...draft, notes })} />
      </div>
      <div className="recap">
        <div><span className="muted">Netto</span><b className={`figure${valid && Math.abs(net - 100) > 0.05 ? " warn-text" : ""}`}>
          {valid ? formatWeight(net) : "n.d."}</b></div>
        <div><span className="muted">Lordo · leva</span><span className="figure">
          {valid ? `${formatWeight(gross)} · ${net ? formatNumber(gross / net, 2) : "—"}×` : "n.d."}</span></div>
      </div>
      {error ? <div className="error-banner">{error}</div> : null}
      <PanelFormActions submit="Salva ripartizione" disabled={saving} onCancel={onClose} />
    </form>
  </SidePanel>;
}
