/**
 * Giro C8 della linguetta Fisco (mockup docs/design/mockups/cripto-fisco.html,
 * viste «C8»): l'imposta sul valore con il prospetto per contenitore, lo stato
 * dell'anno e la sua chiusura.
 */

import { useState, type ReactNode } from "react";

import { closeCryptoTaxYear } from "../../api/crypto";
import Icon from "../../components/ui/Icon";
import { Card } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import SidePanel from "../../components/ui/SidePanel";
import Switch from "../../components/ui/Switch";
import { NOT_APPLICABLE, errorMessage, formatCurrency, formatDate, formatInteger, plural } from "../../lib/format";
import type { TaxYear, TaxYearDetail, TaxYearState, ValueTaxProspectus, ValueTaxRow, ValueTaxYear } from "../../types/crypto";
import { day } from "./tax";

/** Un valore arrotondato all'euro, come nel prospetto: «41.850 €». */
const euro = (value: number | null | undefined): string => (value == null ? NOT_APPLICABLE : `${formatInteger(value)} €`);

const differs = (a: number | null | undefined, b: number | null | undefined, tolerance = 0.005): boolean =>
  a != null && b != null && Math.abs(a - b) >= tolerance;

/** Aperto, dichiarato (dall'Excel), chiuso (nell'app): lo stato di un anno in una pillola. */
export function YearStatePill({ state, estimate = false }: { state: Pick<TaxYearState, "status" | "origin">; estimate?: boolean }) {
  if (state.status === "closed") return <Pill tone="neutral">{state.origin === "app" ? "chiuso" : "dichiarato"}</Pill>;
  return <Pill tone="measured">{estimate ? "aperto · stima a oggi" : "aperto"}</Pill>;
}

/** Negli Anni: un anno per riga, con il dichiarato accanto al ricalcolo. */
export function ValueTaxYearsCard({ years, onYear }: { years: ValueTaxYear[]; onYear: (year: number) => void }) {
  if (!years.length) return null;
  return <Card title="Imposta sul valore · prospetto per contenitore" aside={<span className="muted">2‰ del valore al 31/12, pesato sui giorni · clic su un anno per le righe</span>}>
    <div className="table-wrap"><table className="data-table cvt-years">
      <thead><tr>
        <th>Anno</th><th>Stato</th><th className="num">Contenitori</th><th className="num">Valore iniziale</th><th className="num">Valore finale</th>
        <th className="num">Imposta</th><th className="num">Trattenuta</th><th className="num">Da versare</th>
      </tr></thead>
      <tbody>{years.map((year) => {
        const declared = year.declared_totals;
        const open = () => onYear(year.year);
        return <tr key={year.year} className="clickable" onClick={open} tabIndex={0} onKeyDown={(event) => { if (event.key === "Enter") open(); }}>
          <td className="figure ctax-year">{year.year}</td>
          <td><YearStatePill state={year} estimate={year.estimate} /></td>
          <td className="num">{year.containers}</td>
          <td className="num">{euro(year.totals.initial_eur)}</td>
          <td className="num"><Twin value={euro(year.totals.final_eur)}
            note={declared ? `dichiarato ${euro(declared.final_eur)}` : year.estimate ? "ai prezzi di oggi" : null}
            warn={differs(year.totals.final_eur, declared?.final_eur, 0.5)} /></td>
          <td className="num"><Twin value={formatCurrency(year.totals.tax_eur)}
            note={declared?.tax_eur != null ? `dichiarato ${formatCurrency(declared.tax_eur)}` : null} warn={differs(year.totals.tax_eur, declared?.tax_eur)} /></td>
          <td className="num">{year.totals.withheld_eur ? formatCurrency(year.totals.withheld_eur) : NOT_APPLICABLE}</td>
          <td className="num"><Twin value={<b>{formatCurrency(year.totals.due_eur)}</b>}
            note={declared?.due_eur != null ? `dichiarato ${formatCurrency(declared.due_eur)}` : null} warn={differs(year.totals.due_eur, declared?.due_eur)} /></td>
        </tr>;
      })}</tbody>
    </table></div>
    <p className="card-note">Il valore finale è quello al 31/12 ai prezzi di chiusura dell&apos;app, senza gli euro sui conti; il valore iniziale è il finale dell&apos;anno prima (quello dichiarato, se c&apos;è) più gli euro spesi in acquisti nell&apos;anno, come nell&apos;Excel. Gli anni dichiarati restano quelli congelati: il ricalcolo sta accanto.</p>
  </Card>;
}

function Twin({ value, note, warn = false }: { value: ReactNode; note: string | null; warn?: boolean }) {
  return <span className="ctax-twin"><span>{value}</span>{note ? <span className={`sub${warn ? " ctax-diff" : ""}`}>{note}</span> : null}</span>;
}

/** «tutto l'anno» o «dal 20/10/2026», e i giorni sotto. */
function heldText(row: ValueTaxRow, year: number): { main: string; sub: string } {
  const full = row.held_from_start && !row.emptied;
  const main = full ? "tutto l'anno"
    : row.emptied ? `${row.held_from_start ? "dal 1° gennaio" : `dal ${formatDate(row.start_day)}`} al ${formatDate(row.end_day)}`
      : `dal ${formatDate(row.start_day)}`;
  const reason = row.emptied ? "svuotato" : row.held_from_start ? "" : `vuoto a fine ${year - 1}`;
  return { main, sub: [plural(row.days, "giorno", "giorni"), reason].filter(Boolean).join(" · ") };
}

/** Nel dettaglio dell'anno: una riga per contenitore, con il dichiarato sotto il ricalcolo. */
export function ProspectusCard({ prospectus }: { prospectus: ValueTaxProspectus }) {
  const rows = prospectus.rows;
  const hasDeclared = Boolean(prospectus.declared_totals);
  const payments = rows.flatMap((row) => row.payments.map((payment) => ({ ...payment, container: row.container })));
  return <Card title="Imposta sul valore · prospetto per contenitore"
    aside={<span className="muted">{prospectus.estimate ? "valori finali ai prezzi di oggi: diventano quelli del 31/12 dal 1° gennaio"
      : hasDeclared ? "ricalcolo, con il dichiarato sotto · le differenze in arancio" : "valori al 31/12 ai prezzi di chiusura"}</span>}>
    {rows.length ? <div className="table-wrap"><table className="data-table cvt-table">
      <thead><tr>
        <th>Contenitore</th><th>Posseduto</th><th className="num">Valore iniziale</th><th className="num">Valore finale</th>
        <th className="num">Imposta 2‰</th><th className="num">Trattenuta</th><th className="num">Da versare</th>
      </tr></thead>
      <tbody>{rows.map((row) => {
        const held = heldText(row, prospectus.year);
        const declared = row.declared;
        return <tr key={row.container}>
          <td>{row.container}<span className="sub">{[venuesText(row), row.withheld ? "bollo trattenuto dall'intermediario" : ""].filter(Boolean).join(" · ")}</span></td>
          <td className="small">{held.main}<span className="sub">{held.sub}</span></td>
          <td className="num"><Twin value={euro(row.initial_eur)}
            note={`${euro(row.previous_final_eur)}${row.previous_source === "declared" ? ` dichiarati ${prospectus.year - 1}` : row.previous_source === "regrouped" ? ` al 31/12/${prospectus.year - 1} (contenitore cambiato)` : ""} + ${euro(row.invested_eur)} investiti`} /></td>
          <td className="num"><Twin value={euro(row.final_eur)}
            note={declared?.final_eur != null ? `dichiarato ${euro(declared.final_eur)}` : row.emptied ? `al ${formatDate(row.end_day)}` : null}
            warn={differs(row.final_eur, declared?.final_eur, 0.5)} /></td>
          <td className="num"><Twin value={formatCurrency(row.tax_eur)}
            note={declared?.tax_eur != null ? `dichiarato ${formatCurrency(declared.tax_eur)}` : null}
            warn={differs(row.tax_eur, declared?.tax_eur)} /></td>
          <td className="num">{row.withheld ? <Twin value={formatCurrency(row.withheld_eur)}
            note={row.payments.length ? `pagati ${plural(row.payments.length, "prelievo", "prelievi")}` : prospectus.estimate ? `si paga nel ${prospectus.year + 1}` : null} /> : NOT_APPLICABLE}</td>
          <td className="num"><b>{formatCurrency(row.due_eur)}</b></td>
        </tr>;
      })}</tbody>
      <tfoot><tr>
        <td colSpan={2}><b>Totale</b></td>
        <td className="num">{euro(prospectus.totals.initial_eur)}</td>
        <td className="num">{euro(prospectus.totals.final_eur)}</td>
        <td className="num">{formatCurrency(prospectus.totals.tax_eur)}</td>
        <td className="num">{prospectus.totals.withheld_eur ? formatCurrency(prospectus.totals.withheld_eur) : NOT_APPLICABLE}</td>
        <td className="num"><b>{formatCurrency(prospectus.totals.due_eur)}</b></td>
      </tr></tfoot>
    </table></div> : <p className="muted small">Nessun contenitore con cripto nell&apos;anno.</p>}
    {prospectus.warnings.length || payments.length ? <div className="note-box cvt-note">
      <Icon name="warn" size={15} />
      <span>
        {prospectus.warnings.length ? <><b>Fuori dal valore, senza prezzo:</b> {prospectus.warnings.map((text) => text.replace(/^crypto\.[a-z_]+: /, "")).join(" ")} Le quote di pool non hanno valore. </> : null}
        {payments.length ? <><b>Pagamenti del bollo trovati nel registro</b> (l&apos;anno dopo): {payments.map((payment) => `${payment.container} ${day(payment.at)} ${payment.eur != null ? formatCurrency(payment.eur) : "senza valore"}`).join(" · ")}.</> : null}
      </span>
    </div> : null}
    <p className="card-note">Righe del quadro W (RW nel modello Redditi): un contenitore per riga, come nell&apos;Excel; il contenitore si sceglie sulla venue, in Wallet ed exchange. Posseduto: dal 1° gennaio se c&apos;era un saldo, altrimenti dalla prima operazione che porta cripto. L&apos;app prepara i numeri, non compila la dichiarazione.</p>
  </Card>;
}

function venuesText(row: ValueTaxRow): string {
  const names = row.venues.filter((name) => name !== row.container);
  if (!names.length) return "";
  return names.length <= 2 ? names.join(", ") : `${names.slice(0, 2).join(", ")} e altre ${names.length - 2}`;
}

/** Il pannello «Chiudi l'anno»: cosa si congela, cosa resta da sistemare, conferma. */
export function CloseYearPanel({ data, onClose, onClosed }: { data: TaxYearDetail; onClose: () => void; onClosed: (detail: TaxYearDetail) => void }) {
  const [checked, setChecked] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const summary: TaxYear | null = data.summary;
  const prospectus = data.prospectus;
  const pending = [
    summary?.unvalued ? plural(summary.unvalued, "provento da valutare", "proventi da valutare") : "",
    data.warnings.some((warning) => warning.code === "crypto.lots_short") ? "cessioni oltre gli strati" : "",
    prospectus?.warnings.length ? plural(prospectus.warnings.length, "contenitore con asset senza prezzo", "contenitori con asset senza prezzo") : "",
  ].filter(Boolean);
  const submit = async () => {
    setSaving(true);
    setError("");
    try {
      onClosed(await closeCryptoTaxYear(data.year));
    } catch (currentError) {
      setError(errorMessage(currentError));
      setSaving(false);
    }
  };
  return <SidePanel title={<><Icon name="lock" size={16} /> Chiudi il {data.year}</>} onClose={onClose}
    footer={<>
      <button type="button" className="button button-quiet" onClick={onClose}>Annulla</button>
      <button type="button" className="button button-primary" disabled={!checked || saving} onClick={submit}><Icon name="lock" size={14} />Chiudi il {data.year}</button>
    </>}>
    <p className="small">Si congelano i numeri di oggi, calcolati con le chiusure del 31/12/{data.year}: diventano il dichiarato dell&apos;anno e il valore finale diventa il valore iniziale del {data.year + 1}. Il registro resta modificabile: una correzione dopo la chiusura cambia gli strati e il ricalcolo, non questi numeri. Si può riaprire.</p>
    {summary ? <dl className="cvt-kv">
      <div><dt>Plusvalenze nette</dt><dd>{formatCurrency(summary.net_eur)}</dd></div>
      <div><dt>Proventi</dt><dd>{formatCurrency(summary.income_eur)}</dd></div>
      <div><dt>Imposta stimata</dt><dd>{formatCurrency(summary.tax_estimate_eur)}</dd></div>
      <div><dt>Imposta sul valore</dt><dd>{formatCurrency(prospectus?.totals.due_eur ?? 0)}</dd></div>
    </dl> : null}
    {prospectus?.rows.length ? <div>
      <h3 className="cvt-sect">Prospetto che si congela <span className="muted">{plural(prospectus.rows.length, "contenitore", "contenitori")}</span></h3>
      <table className="data-table compact-table"><tbody>{prospectus.rows.map((row) => <tr key={row.container}>
        <td>{row.container}<span className="sub">{row.withheld ? "trattenuta dall'intermediario" : plural(row.days, "giorno", "giorni")}</span></td>
        <td className="num">{euro(row.final_eur)}</td>
        <td className="num">{formatCurrency(row.due_eur)}</td>
      </tr>)}</tbody></table>
    </div> : null}
    {pending.length ? <div className="note-box"><Icon name="warn" size={15} /><span><b>Da sistemare, se vuoi, prima di chiudere:</b> {pending.join(" · ")}. Non blocca la chiusura.</span></div> : null}
    <Switch checked={checked} onChange={setChecked}><span className="switch-text">Ho controllato: chiudo con questi numeri</span></Switch>
    {error ? <div className="error-banner">{error}</div> : null}
  </SidePanel>;
}
