import { useMemo, useState } from "react";
import { Link } from "react-router-dom";

import {
  compoundCryptoAdjustment, explainCryptoDifference, getCryptoOperationOptions, reopenCryptoDifference
} from "../../api/crypto";
import SegmentedControl from "../../components/SegmentedControl";
import Icon from "../../components/ui/Icon";
import { Card } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import SidePanel from "../../components/ui/SidePanel";
import { NOT_APPLICABLE, errorMessage, formatCurrency, formatSignedCurrency } from "../../lib/format";
import type { CryptoOperation, OperationKind, OperationOptions, Reconcile, ReconcileRow } from "../../types/crypto";
import { AssetBadge, NETWORK_LABELS, formatQuantity } from "./common";
import OperationForm, { type OperationSeed } from "./OperationForm";
import { KIND_INFO, dayAndTime, fromRomeInput, signedQuantity, toRomeInput } from "./operations";

const rowKey = (row: ReconcileRow) => `${row.venue_id}|${row.network ?? ""}|${row.asset.id}`;
const SUGGESTED: OperationKind[] = ["fee", "transfer", "swap", "spend", "reward", "buy", "sell"];

export default function ReconcileCard({ data, onChanged, onMessage }: {
  data: Reconcile;
  onChanged: (next?: Reconcile) => void;
  onMessage: (text: string) => void;
}) {
  const [all, setAll] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [explaining, setExplaining] = useState<ReconcileRow | null>(null);
  const [compound, setCompound] = useState(false);
  const [form, setForm] = useState<{ seed: OperationSeed; options: OperationOptions } | null>(null);
  const [error, setError] = useState("");
  const { summary } = data;

  const rows = data.rows.filter((row) => all || row.status === "mismatch" || row.status === "explained");
  const pickedRows = data.rows.filter((row) => picked.has(rowKey(row)));
  const pickedVenues = new Set(pickedRows.map((row) => row.venue_id));
  const gone = pickedRows.filter((row) => Number(row.difference) < 0).reduce((sum, row) => sum + Math.abs(row.difference_eur ?? 0), 0);
  const came = pickedRows.filter((row) => Number(row.difference) > 0).reduce((sum, row) => sum + Math.abs(row.difference_eur ?? 0), 0);

  function toggle(row: ReconcileRow) {
    setPicked((current) => {
      const next = new Set(current);
      const key = rowKey(row);
      if (next.has(key)) next.delete(key); else next.add(key);
      return next;
    });
  }

  async function openForm(seed: OperationSeed) {
    try {
      setForm({ seed, options: await getCryptoOperationOptions() });
      setExplaining(null);
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }

  if (!summary.registry_operations) {
    return <Card title="Letto e atteso" id="letto-atteso">
      <p>Il registro delle operazioni è vuoto: il confronto fra saldo letto e saldo atteso parte quando ci sono le operazioni. <Link to="/crypto/operations/import">Importa un registro</Link> o <Link to="/crypto/operations">registra la prima operazione</Link>.</p>
    </Card>;
  }

  return <Card title="Letto e atteso" id="letto-atteso" aside={<>
    {summary.mismatch ? <Pill tone="estimate">{summary.mismatch === 1 ? "1 riga da spiegare" : `${summary.mismatch} righe da spiegare`}</Pill> : null}
    <Pill tone="measured">{summary.ok} tornano</Pill>
    {summary.explained ? <Pill tone="neutral">{summary.explained === 1 ? "1 spiegata" : `${summary.explained} spiegate`}</Pill> : null}
    <SegmentedControl small ariaLabel="Quali righe" value={all ? "all" : "open"} onChange={(value) => setAll(value === "all")}
      options={[{ value: "open", label: "Da spiegare" }, { value: "all", label: "Tutte" }]} />
  </>}>
    {error ? <div className="error-banner">{error}</div> : null}
    {rows.length ? <div className="table-wrap"><table className="data-table compact-table reconcile-table">
      <thead><tr><th className="pick"><span className="sr-only">Scegli</span></th><th>Venue</th><th>Asset</th><th className="num">Letto</th><th className="num">Atteso dal registro</th><th className="num">Differenza</th><th className="num">Valore</th><th>Da quando</th><th aria-hidden="true" /></tr></thead>
      <tbody>{rows.map((row) => {
        const muted = row.status === "explained" || row.status === "ok" || row.status === "not_read";
        const key = rowKey(row);
        return <tr key={key} className={`${picked.has(key) ? "picked" : ""}${muted ? " is-muted" : ""}`}>
          <td className="pick">{row.status === "mismatch" ? <input type="checkbox" checked={picked.has(key)} aria-label={`Scegli ${row.asset.symbol} su ${row.venue_name}`} onChange={() => toggle(row)} /> : null}</td>
          <td><b>{row.venue_name}</b>{row.network ? <span className="sub">{NETWORK_LABELS[row.network] ?? row.network}</span> : row.venue_kind === "manual" ? <span className="sub">dichiarato</span> : null}</td>
          <td><span className="leg"><AssetBadge asset={row.asset} size={18} />{row.asset.symbol}</span></td>
          <td className="num figure" title={row.read}>{formatQuantity(row.read)}</td>
          <td className="num figure" title={row.expected}>{formatQuantity(row.expected)}</td>
          <td className={`num figure${row.status === "mismatch" ? " status-warn" : ""}`} title={row.difference}>{row.status === "ok" ? "torna" : signedQuantity(row.difference, "").trim()}</td>
          <td className="num">{row.status === "ok" || row.difference_eur == null ? NOT_APPLICABLE : formatSignedCurrency(row.difference_eur)}</td>
          <td className="small">{row.status === "explained" && row.explanation ? <span className="muted">spiegata · {row.explanation.note}</span>
            : row.status === "not_read" ? <span className="muted">rete non letta</span>
            : row.status === "mismatch" ? <>{row.since ? `dal ${row.since.split("-").reverse().join("/").slice(0, 5)}` : "dall'ultima lettura"}
              {row.explanation?.stale ? <span className="sub">la nota «{row.explanation.note}» valeva per {formatQuantity(row.explanation.difference)}</span> : null}</> : null}</td>
          <td className="num">{row.status === "explained"
            ? <button type="button" className="link-action" onClick={() => void reopenCryptoDifference({ venue_id: row.venue_id, network: row.network, asset_id: row.asset.id }).then((next) => { onChanged(next); onMessage(`${row.asset.symbol} su ${row.venue_name} torna da spiegare.`); }).catch((currentError) => setError(errorMessage(currentError)))}>Riapri</button>
            : row.status === "mismatch" ? <button type="button" className="link-action" onClick={() => setExplaining(row)}>Spiega</button> : null}</td>
        </tr>;
      })}</tbody>
    </table></div> : <p className="muted">{summary.compared ? "Tutte le righe tornano." : "Nessun saldo letto da confrontare con il registro."}</p>}
    {pickedRows.length ? <div className="reconcile-sel">
      <span><b>{pickedRows.length === 1 ? "1 riga scelta" : `${pickedRows.length} righe scelte`}</b>{pickedVenues.size === 1 ? ` su ${pickedRows[0].venue_name}` : " su venue diverse"} · sparite <span className="figure">{formatCurrency(gone)}</span>, comparse <span className="figure">{formatCurrency(came)}</span></span>
      <span className="end">
        <button type="button" className="button button-quiet" onClick={() => setPicked(new Set())}>Deseleziona</button>
        <button type="button" className="button button-primary" disabled={pickedRows.length < 2 || pickedVenues.size !== 1} onClick={() => setCompound(true)}
          title={pickedVenues.size !== 1 ? "Righe di venue diverse non si uniscono: ogni venue ha la sua rettifica" : undefined}>Registra come rettifica composta</button>
      </span>
    </div> : null}
    <p className="card-note">L'atteso è il saldo del registro per venue, rete e asset all'ora della lettura: un'operazione registrata dopo conta dalla prossima verifica. Le righe spiegate senza operazione restano in elenco, in grigio, con la loro nota; se la differenza cambia tornano da spiegare.</p>

    {explaining ? <ExplainPanel row={explaining} onClose={() => setExplaining(null)}
      onOperation={(seed) => void openForm(seed)}
      onExplain={async (note) => {
        const next = await explainCryptoDifference({ venue_id: explaining.venue_id, network: explaining.network, asset_id: explaining.asset.id, note });
        setExplaining(null);
        onChanged(next);
        onMessage(`${explaining.asset.symbol} su ${explaining.venue_name}: spiegata senza operazione.`);
      }} /> : null}
    {compound && pickedRows.length ? <CompoundPanel rows={pickedRows} onClose={() => setCompound(false)}
      onSaved={(operation) => {
        setCompound(false);
        setPicked(new Set());
        onMessage(`Rettifica composta registrata il ${dayAndTime(operation.at).day}: si vede nel registro come Scambio.`);
        onChanged();
      }} /> : null}
    {form ? <OperationForm options={form.options} seed={form.seed} onClose={() => setForm(null)}
      onSaved={(operation) => {
        setForm(null);
        onMessage(`${operation.kind_label} registrato: la riga torna alla prossima lettura se l'operazione è prima della lettura.`);
        onChanged();
      }} /> : null}
  </Card>;
}

function ExplainPanel({ row, onClose, onOperation, onExplain }: {
  row: ReconcileRow;
  onClose: () => void;
  onOperation: (seed: OperationSeed) => void;
  onExplain: (note: string) => Promise<void>;
}) {
  const [choice, setChoice] = useState<"operation" | "adjustment" | "note">("operation");
  const [kind, setKind] = useState<OperationKind>(row.suggested_kind ?? "fee");
  const proposedAt = row.first_mismatch_at ?? row.observed_at ?? new Date().toISOString();
  const [atInput, setAtInput] = useState(toRomeInput(proposedAt));
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const difference = Number(row.difference);
  const magnitude = row.difference.replace("-", "");
  const leg = (role: "in" | "out" | "fee") => ({ venue_id: row.venue_id, network: row.network, asset_id: row.asset.id, quantity: magnitude, role });

  async function next() {
    setError("");
    const at = fromRomeInput(atInput) ?? proposedAt;
    if (choice === "operation") {
      const role = kind === "fee" ? "fee" : difference > 0 ? "in" : "out";
      onOperation({ kind, at, legs: kind === "transfer" ? [leg(difference > 0 ? "in" : "out")] : [leg(role)], subtype: kind === "reward" ? "staking" : null });
    } else if (choice === "adjustment") {
      onOperation({ kind: "adjustment", at, legs: [leg(difference > 0 ? "in" : "out")], reason: "" });
    } else {
      if (!note.trim()) { setError("Scrivi perché la differenza non chiede un'operazione."); return; }
      setSaving(true);
      try { await onExplain(note.trim()); } catch (currentError) { setError(errorMessage(currentError)); setSaving(false); }
    }
  }

  return <SidePanel title="Spiega la differenza" onClose={onClose}
    footer={<>
      <span className="op-footer-note" />
      <button type="button" className="button button-quiet" onClick={onClose}>Annulla</button>
      <button type="button" className="button button-primary" disabled={saving} onClick={() => void next()}>{choice === "note" ? "Salva la nota" : "Continua"}</button>
    </>}>
    <div className="panel-form">
      <dl className="op-kv">
        <div><dt>Dove</dt><dd><b>{row.venue_name}</b></dd><dd className="small muted">{[row.network ? NETWORK_LABELS[row.network] ?? row.network : null, row.asset.symbol].filter(Boolean).join(" · ")}</dd></div>
        <div><dt>Differenza</dt><dd className="figure status-warn">{signedQuantity(row.difference, row.asset.symbol)}</dd>
          <dd className="small muted">{row.difference_eur != null ? `${formatSignedCurrency(row.difference_eur)} · ` : ""}{difference < 0 ? "letto meno dell'atteso" : "letto più dell'atteso"}</dd></div>
      </dl>
      {row.timeline.length ? <div>
        <div className="sect-title">Quando è comparsa <span className="muted">dalle fotografie dei saldi</span></div>
        <div className="timeline">{row.timeline.map((point) => <div key={point.day}>
          <span className="figure">{point.day.split("-").reverse().join("/").slice(0, 5)}</span>
          <span>letto {formatQuantity(point.read)} · atteso {formatQuantity(point.expected)}</span>
          {point.ok ? <span className="status-ok">torna</span> : <span className="status-warn">{signedQuantity(point.difference, "").trim()}</span>}
        </div>)}</div>
      </div> : null}
      <div className="radio-list" role="radiogroup" aria-label="Come spiegarla">
        <label className={`choice${choice === "operation" ? " on" : ""}`}>
          <input type="radio" name="explain" checked={choice === "operation"} onChange={() => setChoice("operation")} />
          <b>Registra l'operazione che manca</b>
          <span className="sub">Quasi sempre è la strada giusta: il registro dice com'è andata davvero.</span>
          {choice === "operation" ? <div className="more op-f2">
            <label className="field-stack compact-field"><span>Tipo proposto</span>
              <select value={kind} onChange={(event) => setKind(event.target.value as OperationKind)}>
                {SUGGESTED.map((item) => <option key={item} value={item}>{KIND_INFO[item].label}</option>)}
              </select>
              <small className="field-hint">{difference < 0 ? (row.venue_kind === "wallet" ? "in meno su una rete sola: di solito è gas" : "in meno: una commissione o un'uscita") : "in più: di solito un provento"}</small>
            </label>
            <label className="field-stack compact-field"><span>Data</span>
              <input type="datetime-local" value={atInput} onChange={(event) => setAtInput(event.target.value)} />
              <small className="field-hint">{row.previous_ok ? `fra il ${row.previous_ok.split("-").reverse().join("/").slice(0, 5)} e la prima lettura che non torna: correggila se la sai` : "la lettura in cui è comparsa: correggila se la sai"}</small>
            </label>
          </div> : null}
        </label>
        <label className={`choice${choice === "adjustment" ? " on" : ""}`}>
          <input type="radio" name="explain" checked={choice === "adjustment"} onChange={() => setChoice("adjustment")} />
          <b>Rettifica libera</b>
          <span className="sub">Quando non sai che cosa è successo: {formatQuantity(magnitude)} {row.asset.symbol} {difference < 0 ? "in meno, il costo resta sull'asset che rimane" : "in più, a costo zero se non lo indichi"}. Motivo obbligatorio.</span>
        </label>
        <label className={`choice${choice === "note" ? " on" : ""}`}>
          <input type="radio" name="explain" checked={choice === "note"} onChange={() => setChoice("note")} />
          <b>Spiegata, senza operazione</b>
          <span className="sub">Quando il registro ha ragione e la lettura no (per esempio ricompense non ritirate o un unbonding in corso). La riga resta, in grigio, con la tua nota.</span>
          {choice === "note" ? <div className="more"><textarea rows={2} value={note} maxLength={500} placeholder="Ricompense di staking non ancora ritirate…" onChange={(event) => setNote(event.target.value)} /></div> : null}
        </label>
      </div>
      {error ? <div className="error-banner">{error}</div> : null}
    </div>
  </SidePanel>;
}

function CompoundPanel({ rows, onClose, onSaved }: { rows: ReconcileRow[]; onClose: () => void; onSaved: (operation: CryptoOperation) => void }) {
  const latest = useMemo(() => rows.map((row) => row.first_mismatch_at ?? row.observed_at ?? "").sort().at(-1) || new Date().toISOString(), [rows]);
  const [atInput, setAtInput] = useState(toRomeInput(latest));
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const gone = rows.filter((row) => Number(row.difference) < 0);
  const came = rows.filter((row) => Number(row.difference) > 0);
  const value = (list: ReconcileRow[]) => list.reduce((sum, row) => sum + Math.abs(row.difference_eur ?? 0), 0);

  async function save() {
    if (!reason.trim()) { setError("Scrivi il motivo: resta nel registro."); return; }
    setSaving(true);
    setError("");
    try {
      onSaved(await compoundCryptoAdjustment({
        venue_id: rows[0].venue_id,
        rows: rows.map((row) => ({ network: row.network, asset_id: row.asset.id })),
        at: fromRomeInput(atInput) ?? latest,
        reason: reason.trim(),
      }));
    } catch (currentError) {
      setError(errorMessage(currentError));
      setSaving(false);
    }
  }

  return <SidePanel title="Rettifica composta" onClose={onClose} focusField
    footer={<>
      <span className="op-footer-note">Si vede nel registro come Scambio · rettifica composta, e si toglie come ogni operazione.</span>
      <button type="button" className="button button-quiet" onClick={onClose}>Annulla</button>
      <button type="button" className="button button-primary" disabled={saving || !gone.length || !came.length} onClick={() => void save()}>Registra la rettifica</button>
    </>}>
    <div className="panel-form">
      <p className="panel-note">Le {rows.length} differenze scelte diventano un'operazione sola: uno <b>scambio non rilevante a più gambe</b> su {rows[0].venue_name}. Ciò che è sparito cede il suo costo a ciò che è comparso.</p>
      <div className="recap">
        <div className="recap-title">Gambe</div>
        <div><span>Sparito</span><span className="legs">{gone.map((row) => <span key={rowKey(row)} className="leg leg-out">{signedQuantity(row.difference, row.asset.symbol)}</span>)}</span></div>
        <div><span>Comparso</span><span className="legs">{came.map((row) => <span key={rowKey(row)} className="leg leg-in">{signedQuantity(row.difference, row.asset.symbol)}</span>)}</span></div>
        <div><span className="muted">Valore, ai prezzi di oggi</span><span className="figure">{formatCurrency(value(gone))} → {formatCurrency(value(came))}</span></div>
      </div>
      {!gone.length || !came.length ? <div className="error-banner">Una rettifica composta ha qualcosa che sparisce e qualcosa che compare: per differenze dello stesso verso usa la rettifica libera.</div> : null}
      <div className="op-f2">
        <label className="field-stack compact-field"><span>Data e ora</span>
          <input type="datetime-local" value={atInput} onChange={(event) => setAtInput(event.target.value)} />
          <small className="field-hint">la lettura in cui le differenze sono comparse</small>
        </label>
        <label className="field-stack compact-field"><span>Venue</span>
          <select disabled><option>{rows[0].venue_name}</option></select>
          <small className="field-hint">le righe scelte sono tutte qui</small>
        </label>
      </div>
      <label className="field-stack compact-field"><span>Motivo</span>
        <textarea rows={2} value={reason} maxLength={1000} placeholder="Conversione della polvere fatta dall'exchange…" onChange={(event) => setReason(event.target.value)} />
        <small className="field-hint">obbligatorio</small>
      </label>
      {error ? <div className="error-banner">{error}</div> : null}
      <p className="note-box"><Icon name="help" size={16} /><span>Per il fisco è come uno scambio: il costo delle monete sparite passa a quelle comparse, con la data dello scambio. Nessun risultato, nessun provento. Righe di venue diverse non si possono unire: ogni venue ha la sua rettifica.</span></p>
    </div>
  </SidePanel>;
}
