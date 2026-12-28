import { useRef, useState, type FormEvent } from "react";
import { ApiError } from "../../api/http";
import { createPortfolioState, updatePortfolioState } from "../../api/portfolioStates";
import DecimalField from "../../components/DecimalField";
import SearchableSelect, { type SearchableOption } from "../../components/SearchableSelect";
import SegmentedControl from "../../components/SegmentedControl";
import TextField from "../../components/TextField";
import Icon from "../../components/ui/Icon";
import SidePanel from "../../components/ui/SidePanel";
import { useHistoryDraft } from "../../history/HistoryProvider";
import { errorMessage, formatCurrency, formatDate, formatNumber, formatPrice } from "../../lib/format";
import { PORTFOLIO_CATEGORIES, categoryLabel } from "../../lib/organization";
import { readChange, statePayload, switchStateMode, type StateDraft, type StateDraftMode, type StateRowDraft } from "../../lib/portfolioStates";
import type { CategoryId } from "../../types/organization";
import type { PortfolioState } from "../../types/portfolioStates";

const FORM_ID = "portfolio-state-form";
const quantityText = (n: number) => formatNumber(n, Number.isInteger(n) ? 0 : 4);

/**
 * Uno stato si scrive com'e': data, strumenti con le quote e la categoria, liquidita'.
 * Niente prezzi di carico. Partendo da un altro stato si possono scrivere le quote
 * finali oppure gli acquisti e le vendite. Il valore lo calcola il backend ai prezzi
 * di oggi, dopo il salvataggio. Si scrive nel pannello laterale.
 */
export default function StateEditor({ base, initial, options, defaults, onSaved, onCancel }: {
  /** Lo stato che si modifica; assente per uno nuovo, anche se copiato da un altro. */
  base?: PortfolioState; initial: StateDraft; options: SearchableOption[];
  /** La categoria predefinita di ogni scheda, per dire cosa vale senza una scelta. */
  defaults: Map<string, CategoryId | null>;
  onSaved: (state: PortfolioState) => void; onCancel: () => void;
}) {
  const [draft, setDraft] = useState(initial);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const busy = useRef(false);
  useHistoryDraft(`portfolio-state-${base?.id ?? "new"}`, dirty, async () => {});
  const valued = new Map((base?.rows ?? []).map(r => [r.card_id, r]));
  const chosen = new Set(draft.rows.map(r => r.card_id));
  const previous = draft.previous;
  const delta = draft.mode === "delta" && !!previous;

  function change(next: Partial<StateDraft>) { setDraft(current => ({ ...current, ...next })); setDirty(true); }
  function changeRow(index: number, row: Partial<StateRowDraft>) {
    change({ rows: draft.rows.map((r, i) => i === index ? { ...r, ...row } : r) });
  }
  function switchMode(mode: StateDraftMode) {
    try { setDraft(switchStateMode(draft, mode)); setDirty(true); setError(""); }
    catch (e) { setError(`${errorMessage(e)} Correggi prima di cambiare modo.`); }
  }
  /** Il risultato di una variazione, se si legge: "—" finche' il testo non e' un numero. */
  function after(before: number, text: string): string {
    try { return quantityText(before + readChange(text, "")); } catch { return "—"; }
  }
  function cashAfter(): string {
    if (!previous) return "";
    try { return formatCurrency(previous.cash + readChange(draft.cash, "")); } catch { return "—"; }
  }
  async function save(event: FormEvent) {
    event.preventDefault();
    if (busy.current) return;
    setError("");
    try {
      const values = statePayload(draft);
      busy.current = true; setSaving(true);
      const saved = base ? await updatePortfolioState(base.id, values, base.revision) : await createPortfolioState(values);
      setDirty(false); onSaved(saved);
    } catch (e) {
      setError(errorMessage(e) + (e instanceof ApiError && e.status === 409 ? " Annulla e riapri lo stato." : ""));
    } finally { busy.current = false; setSaving(false); }
  }

  const categorySelect = (row: StateRowDraft, index: number) => {
    const fallback = row.card_id ? defaults.get(row.card_id) ?? valued.get(row.card_id)?.default_category ?? null : null;
    return <select aria-label={`Categoria ${index + 1}`} value={row.category_id}
      onChange={e => changeRow(index, { category_id: e.target.value as CategoryId | "" })}>
      <option value="">{fallback ? `Predefinita (${categoryLabel(fallback)})` : "Da classificare"}</option>
      {PORTFOLIO_CATEGORIES.map(c => <option key={c.id} value={c.id}>{c.label}</option>)}
    </select>;
  };
  const instrumentSelect = (row: StateRowDraft, index: number) =>
    <SearchableSelect label={`Strumento ${index + 1}`} value={row.card_id}
      options={options.filter(o => o.value === row.card_id || !chosen.has(o.value))}
      onChange={card_id => changeRow(index, { card_id })} placeholder="Cerca nome, ticker o ISIN" />;
  const remove = (index: number) => <button type="button" className="icon-button" aria-label={`Rimuovi strumento ${index + 1}`} title="Rimuovi"
    onClick={() => change({ rows: draft.rows.filter((_, i) => i !== index) })}><Icon name="close" /></button>;

  const title = base ? `Modifica lo stato al ${formatDate(base.as_of)}` : previous ? `Nuovo stato dal ${formatDate(previous.as_of)}` : "Nuovo stato";
  return <SidePanel title={title} onClose={onCancel} closeLabel="Chiudi senza salvare" wide focusField
    footer={<>
      <button type="submit" form={FORM_ID} className="button button-primary" disabled={saving}>{saving ? "Salvataggio…" : "Salva stato"}</button>
      <button type="button" className="button button-quiet" onClick={onCancel}>Annulla</button>
    </>}>
  <form id={FORM_ID} className="panel-form state-editor" onSubmit={save} aria-label={base ? `Modifica stato al ${base.as_of}` : "Nuovo stato"}>
    {previous ? <div className="state-mode">
      <SegmentedControl ariaLabel="Come scrivere lo stato" value={draft.mode} onChange={mode => switchMode(mode as StateDraftMode)}
        options={[{ value: "absolute", label: "Quote finali" }, { value: "delta", label: "Acquisti e vendite" }]} />
      <p className="compact-meta">{delta
        ? "Scrivi quanto hai comprato (+) o venduto (−) di ogni strumento e quanto è cambiata la liquidità. Vuoto vuol dire nessun cambiamento."
        : "Scrivi le quote e la liquidità come sono alla nuova data."}</p>
    </div> : null}
    <div className="form-grid">
      <TextField label="Data dello stato" type="date" name="as_of" value={draft.as_of} onChange={as_of => change({ as_of })} />
      {delta ? <DecimalField label="Variazione liquidità (€)" name="cash" value={draft.cash} onChange={cash => change({ cash })}
        hint={`Prima ${formatCurrency(previous.cash)} → dopo ${cashAfter()}`} />
        : <DecimalField label="Liquidità (€)" name="cash" value={draft.cash} onChange={cash => change({ cash })} hint="Disponibile da investire" />}
      <TextField label="Nota" name="note" value={draft.note} onChange={note => change({ note })} placeholder="Facoltativa" />
    </div>
    <div className="table-scroll">
      {delta ? <table className="data-table data-table-compact state-rows">
        <thead><tr><th>Strumento</th><th>Categoria</th><th className="num">Prima</th><th className="num">Variazione (±)</th><th className="num">Dopo</th><th /></tr></thead>
        <tbody>
          {draft.rows.map((row, index) => {
            const before = previous.quantities[row.card_id];
            const held = before != null;
            return <tr key={index}>
              <td>{instrumentSelect(row, index)}</td>
              <td>{categorySelect(row, index)}</td>
              <td className="num">{held ? quantityText(before) : "—"}</td>
              <td className="num"><DecimalField label={`Variazione ${index + 1}`} name={`quantity-${index}`} value={row.quantity} onChange={quantity => changeRow(index, { quantity })} /></td>
              <td className="num">{row.card_id ? after(before ?? 0, row.quantity) : "—"}</td>
              <td>{held
                ? <button type="button" className="button button-small" aria-label={`Vendi tutto lo strumento ${index + 1}`}
                  onClick={() => changeRow(index, { quantity: String(-before).replace(".", ",") })}>Vendi tutto</button>
                : remove(index)}</td>
            </tr>;
          })}
        </tbody>
      </table> : <table className="data-table data-table-compact state-rows">
        <thead><tr><th>Strumento</th><th>Categoria</th><th className="num">Quote o nominale</th><th className="num">Prezzo</th><th className="num">Valore</th><th /></tr></thead>
        <tbody>
          {draft.rows.map((row, index) => {
            const saved = valued.get(row.card_id);
            const unchanged = saved && String(saved.quantity).replace(".", ",") === row.quantity.replace(".", ",");
            return <tr key={index}>
              <td>{instrumentSelect(row, index)}</td>
              <td>{categorySelect(row, index)}</td>
              <td className="num"><DecimalField label={`Quote ${index + 1}`} name={`quantity-${index}`} value={row.quantity} onChange={quantity => changeRow(index, { quantity })} /></td>
              <td className="num">{saved?.price != null ? formatPrice(saved.price) : "—"}</td>
              <td className="num">{unchanged && saved.market_value != null ? formatCurrency(saved.market_value) : "—"}</td>
              <td>{remove(index)}</td>
            </tr>;
          })}
        </tbody>
      </table>}
    </div>
    <div><button type="button" className="button button-small" onClick={() => change({ rows: [...draft.rows, { card_id: "", quantity: "", category_id: "" }] })}><Icon name="plus" />Aggiungi strumento</button></div>
    <p className="compact-meta">Per le obbligazioni indica il nominale: 10.000 € nominali si scrivono 10000. La categoria predefinita è quella della scheda dello strumento. Il valore si aggiorna dopo il salvataggio, ai prezzi di oggi.</p>
    {error ? <div className="error-banner" role="alert">{error}</div> : null}
  </form>
  </SidePanel>;
}
