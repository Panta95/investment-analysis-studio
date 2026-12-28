import { useEffect, useRef, useState } from "react";

import { deleteTaxScenario, saveTaxScenario, simulateTax } from "../../api/tax";
import { useConfirm } from "../../components/ConfirmDialog";
import DecimalField from "../../components/DecimalField";
import { SignedFigure } from "../../components/ui/Figure";
import Icon from "../../components/ui/Icon";
import { Card } from "../../components/ui/Layout";
import { MoreMenu } from "../../components/ui/Menu";
import { Pill } from "../../components/ui/Pill";
import WarnStrip from "../../components/ui/WarnStrip";
import { useAuth } from "../../auth/AuthContext";
import { errorMessage, formatCurrency, formatDate, formatDateTime, formatNumber, formatPrice } from "../../lib/format";
import { estimatedFees, newSale, positionKey, saleDraft, salePayload, taxNumber, type SaleDraft } from "../../lib/tax";
import type { SimulationInputs, SimulationResult, TaxScenario, TaxWorkspace } from "../../types/tax";
import { STANDARD_RATE, cents, differs, instrumentTag, positionEffect } from "./model";

type Filter = "all" | "loss" | "gain";

/**
 * Il simulatore con gli scenari salvati: si parte dalle posizioni (con la plus
 * o minus latente e il suo effetto sulle minus), si compongono le vendite e
 * l'effetto accanto si ricalcola a ogni modifica. Uno scenario salvato si apre
 * già ricalcolato, con il confronto rispetto al salvataggio.
 */
export default function SimulatorTab({ workspace, scenarios, onScenarios }: {
  workspace: TaxWorkspace;
  scenarios: TaxScenario[];
  onScenarios: () => Promise<TaxScenario[]>;
}) {
  const confirm = useConfirm();
  const { canDelete } = useAuth();
  const asOf = workspace.state.as_of;
  const positions = workspace.positions;
  const suggested = new Set(workspace.suggested_profiles ?? []);
  const [scenario, setScenario] = useState<TaxScenario | null>(null);
  const [name, setName] = useState("");
  const [sales, setSales] = useState<SaleDraft[]>([]);
  const [shifted, setShifted] = useState(false);
  const [filter, setFilter] = useState<Filter>("all");
  const [result, setResult] = useState<SimulationResult | null>(null);
  const [calculated, setCalculated] = useState<{ key: string; inputs: SimulationInputs } | null>(null);
  const [computing, setComputing] = useState(false);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const ticket = useRef(0);

  const draftKey = JSON.stringify([asOf, sales, workspace.source_fingerprint]);

  // Il ricalcolo parte quando smetti di scrivere; una risposta superata da una
  // modifica successiva si scarta.
  useEffect(() => {
    const current = ++ticket.current;
    if (!sales.length) { setResult(null); setCalculated(null); setProblem(""); setComputing(false); return; }
    let inputs: SimulationInputs;
    try {
      inputs = { as_of: asOf, sales: sales.map((sale, index) => salePayload(sale, positions, index)) };
    } catch (currentError) {
      setProblem(errorMessage(currentError));
      setComputing(false);
      return;
    }
    setComputing(true);
    const timer = window.setTimeout(() => {
      simulateTax(workspace.wallet.id, inputs).then((value) => {
        if (current !== ticket.current) return;
        setResult(value);
        setCalculated({ key: draftKey, inputs });
        setProblem("");
      }).catch((currentError) => {
        if (current === ticket.current) setProblem(errorMessage(currentError));
      }).finally(() => {
        if (current === ticket.current) setComputing(false);
      });
    }, 300);
    return () => window.clearTimeout(timer);
  }, [draftKey]);

  function open(next: TaxScenario | null) {
    setMessage("");
    setScenario(next);
    setName(next?.name ?? "");
    if (!next) { setSales([]); setShifted(false); return; }
    // Le vendite di uno scenario vecchio non possono precedere la data di oggi:
    // si spostano alla data della vista.
    const drafts = next.inputs.sales.map(saleDraft);
    const moved = drafts.some((sale) => sale.fiscalDate < asOf);
    setShifted(moved);
    setSales(drafts.map((sale) => sale.fiscalDate < asOf ? { ...sale, fiscalDate: asOf } : sale));
  }

  function patch(index: number, values: Partial<SaleDraft>) {
    setMessage("");
    setSales((old) => old.map((sale, i) => {
      if (i !== index) return sale;
      const next = { ...sale, ...values };
      const position = positions.find((item) => positionKey(item) === next.key);
      if (position && !next.manualFees) {
        try { next.fees = String(estimatedFees(position, taxNumber(next.quantity, "Quantità")!, taxNumber(next.price, "Prezzo")!, taxNumber(next.fx, "Cambio")!)).replace(".", ","); }
        catch { /* Si tiene l'ultima stima mentre la cifra è a metà. */ }
      }
      return next;
    }));
  }

  function move(index: number, by: number) {
    setSales((old) => {
      const next = [...old];
      [next[index], next[index + by]] = [next[index + by], next[index]];
      return next;
    });
  }

  async function save(copy: boolean) {
    if (!result || !calculated || calculated.key !== draftKey) return;
    if (!name.trim()) { setProblem("Dai un nome allo scenario per salvarlo."); return; }
    setBusy(true);
    try {
      const saved = await saveTaxScenario(workspace.wallet.id, name.trim(), calculated.inputs, result, copy ? undefined : scenario ?? undefined);
      await onScenarios();
      setScenario(saved);
      setMessage(copy || !scenario ? "Scenario salvato." : "Scenario aggiornato.");
    } catch (currentError) {
      setProblem(errorMessage(currentError));
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!scenario || !await confirm({ title: "Elimina scenario", message: `Eliminare «${scenario.name}»? Gli scenari non si recuperano dalla Cronologia.`, danger: true })) return;
    setBusy(true);
    try {
      await deleteTaxScenario(workspace.wallet.id, scenario);
      await onScenarios();
      open(null);
      setMessage("Scenario eliminato.");
    } catch (currentError) {
      setProblem(errorMessage(currentError));
    } finally {
      setBusy(false);
    }
  }

  const inScenario = new Set(sales.map((sale) => sale.key));
  const shown = positions.filter((item) => filter === "all" || (filter === "loss" ? (item.latent_result_eur ?? 0) < 0 : (item.latent_result_eur ?? 0) > 0));
  const fresh = Boolean(result && calculated?.key === draftKey && !problem);
  const canSave = fresh && !busy && !computing && Boolean(name.trim());

  return <div className="tax-grid">
    <section className="card tax-scenario-bar" aria-label="Scenario da simulare">
      <label className="field-stack compact-field"><span>Scenario</span>
        <select value={scenario?.id ?? ""} onChange={(event) => open(scenarios.find((item) => item.id === event.target.value) ?? null)}>
          <option value="">Nuovo scenario</option>
          {scenarios.map((item) => <option key={item.id} value={item.id}>{item.name} · salvato il {formatDate(item.updated_at)}</option>)}
        </select></label>
      <label className="field-stack compact-field tax-scenario-name"><span>Nome</span>
        <input maxLength={160} placeholder="Es. Fine anno: uso le minus in scadenza" value={name} onChange={(event) => { setName(event.target.value); setMessage(""); }} /></label>
      <button type="button" className="button button-primary" disabled={!canSave} onClick={() => void save(false)}
        title={!sales.length ? "Aggiungi almeno una vendita" : !name.trim() ? "Dai un nome allo scenario" : undefined}>
        {scenario ? "Aggiorna scenario" : "Salva scenario"}
      </button>
      <MoreMenu label="Altre azioni sullo scenario" items={[
        ...(scenario ? [{ label: "Salva come nuovo scenario", icon: "plus" as const, disabled: !canSave, onSelect: () => void save(true) }] : []),
        { label: "Nuovo scenario", icon: "edit" as const, onSelect: () => open(null) },
        ...(scenario && canDelete ? [{ label: "Elimina scenario", icon: "x" as const, danger: true, separated: true, disabled: busy, onSelect: () => void remove() }] : []),
      ]} />
      {message ? <p className="small tax-scenario-message" role="status">{message}</p> : null}
    </section>

    {scenario ? <SavedComparison scenario={scenario} result={fresh ? result : null} shifted={shifted} /> : null}

    <div className="tax-sim">
      <div className="tax-sim-main">
        <Card title="Posizioni dello zainetto" aside={<div className="segmented segmented-small" role="group" aria-label="Filtro delle posizioni">
          {([["all", "Tutte"], ["loss", "In perdita"], ["gain", "In guadagno"]] as const).map(([value, label]) =>
            <button key={value} type="button" className={filter === value ? "active" : undefined} aria-pressed={filter === value} onClick={() => setFilter(value)}>{label}</button>)}
        </div>}>
          <p className="small muted tax-intro">Plus e minus fiscali se vendessi oggi tutta la posizione, all'ultimo prezzo e senza commissioni. La colonna Effetto dice se il risultato tocca le minus.</p>
          {positions.length ? <div className="table-wrap"><table className="data-table tax-positions-table">
            <thead><tr>
              <th>Strumento</th><th className="num">Quantità</th><th className="num">Costo fiscale<span className="sub">prezzo</span></th>
              <th className="num">Plus/minus latente</th><th>Effetto</th><th aria-hidden="true" />
            </tr></thead>
            <tbody>{shown.map((position) => {
              const effect = positionEffect(position, suggested.has(position.card_id));
              const bond = position.instrument_type === "bond";
              return <tr key={positionKey(position)}>
                <td><span className="type-tag">{instrumentTag(position.instrument_type)}</span><span className="row-name">{position.card_name}</span>
                  <span className="sub">{[position.isin, position.portfolio_name].filter(Boolean).join(" · ")}</span></td>
                <td className="num">{bond ? "nom. " : ""}{formatNumber(position.quantity, position.quantity % 1 ? 4 : 0)}</td>
                <td className="num">{formatPrice(position.fiscal_unit_cost_eur)}
                  <span className="sub">{position.price == null ? "prezzo assente" : `${formatPrice(position.price)}${position.currency !== "EUR" ? ` ${position.currency}` : ""}${position.price_date ? ` al ${formatDate(position.price_date).slice(0, 5)}` : ""}`}</span></td>
                <td className="num">{position.latent_result_eur == null ? <span className="muted">n.d.</span> : <SignedFigure value={position.latent_result_eur} />}</td>
                <td><Pill tone={effect.tone}>{effect.label}</Pill></td>
                <td className="num">{inScenario.has(positionKey(position))
                  ? <span className="small muted">nello scenario</span>
                  : <button type="button" className="button button-small" aria-label={`Vendi ${position.card_name}`}
                    onClick={() => { setMessage(""); setSales((old) => [...old, newSale(position, asOf)]); }}><Icon name="plus" size={12} />Vendi</button>}</td>
              </tr>;
            })}
            {!shown.length ? <tr><td colSpan={6} className="empty-state">Nessuna posizione {filter === "loss" ? "in perdita" : "in guadagno"}.</td></tr> : null}
            </tbody>
          </table></div> : <p className="empty-state">Non ci sono posizioni: lo zainetto comprende i portafogli del conto, e le vendite si simulano sui titoli posseduti.</p>}
        </Card>

        <Card title="Vendite dello scenario" aside={<span>Le minus si usano per data fiscale; a parità di data, nell'ordine delle righe</span>}>
          {sales.length ? <>
            <div className="table-wrap"><table className="data-table tax-sales-table">
              <thead><tr>
                <th aria-hidden="true" /><th>Strumento</th><th className="num">Quantità</th><th className="num">Prezzo</th>
                <th className="num">Commissioni €</th><th>Data fiscale</th><th aria-hidden="true" />
              </tr></thead>
              <tbody>{sales.map((sale, index) => {
                const position = positions.find((item) => positionKey(item) === sale.key);
                const label = position?.card_name ?? "posizione non più disponibile";
                return <tr key={index}>
                  <td className="tax-order">
                    <button type="button" aria-label={`Sposta prima: ${label}`} disabled={index === 0} onClick={() => move(index, -1)}>▲</button>
                    <button type="button" aria-label={`Sposta dopo: ${label}`} disabled={index === sales.length - 1} onClick={() => move(index, 1)}>▼</button>
                  </td>
                  <td><span className="row-name">{label}</span>
                    <span className="sub">{position ? `disponibili ${formatNumber(position.quantity, position.quantity % 1 ? 4 : 0)}` : "rimuovila o sostituiscila"}</span></td>
                  <td className="tax-input"><input inputMode="decimal" aria-label={`Quantità da vendere · ${label}`} value={sale.quantity} onChange={(event) => patch(index, { quantity: event.target.value })} /></td>
                  <td className="tax-input"><input inputMode="decimal" aria-label={`Prezzo · ${label}`} value={sale.price} onChange={(event) => patch(index, { price: event.target.value })} /></td>
                  <td className="tax-input"><input inputMode="decimal" aria-label={`Commissioni · ${label}`} value={sale.fees} onChange={(event) => patch(index, { fees: event.target.value, manualFees: true })} /></td>
                  <td className="tax-input"><input type="date" min={asOf} aria-label={`Data fiscale · ${label}`} value={sale.fiscalDate} onChange={(event) => patch(index, { fiscalDate: event.target.value })} /></td>
                  <td><button type="button" className="icon-button" aria-label={`Togli la vendita · ${label}`} onClick={() => setSales((old) => old.filter((_, i) => i !== index))}><Icon name="close" size={14} /></button></td>
                </tr>;
              })}</tbody>
            </table></div>
            <details className="fold tax-sale-advanced">
              <summary><h3>Cambio, rateo e rettifiche delle vendite</h3></summary>
              <div className="fold-body">{sales.map((sale, index) => {
                const position = positions.find((item) => positionKey(item) === sale.key);
                const label = position?.card_name ?? `Vendita ${index + 1}`;
                return <fieldset key={index} className="tax-plain-fieldset tax-advanced-sale">
                  <legend>{label}{position ? <span className="small muted"> · costo fiscale {formatPrice(position.fiscal_unit_cost_eur)} € per {position.instrument_type === "bond" ? "euro nominale" : "quota"}</span> : null}</legend>
                  <div className="form-grid tax-advanced-grid">
                    <DecimalField label="Cambio (€ per unità)" name={`fx-${index}`} value={sale.fx} onChange={(fx) => patch(index, { fx })}
                      hint={position?.currency === "EUR" ? "EUR: 1" : position?.fx_date ? `del ${formatDate(position.fx_date)}` : "da inserire"} />
                    <DecimalField label="Rateo (valuta del titolo)" name={`accrued-${index}`} value={sale.accrued} onChange={(accrued) => patch(index, { accrued })} hint="si toglie dal prezzo tel quel" />
                    <DecimalField label="Costo fiscale venduto (€)" name={`cost-${index}`} value={sale.cost} onChange={(cost) => patch(index, { cost })} hint="facoltativo, con gli oneri d'acquisto" />
                    <DecimalField label="Plus/minus rettificata (€)" name={`result-${index}`} value={sale.result} onChange={(value) => patch(index, { result: value })} hint="facoltativa, senza reddito di capitale" />
                    <DecimalField label="Reddito di capitale (€)" name={`capital-${index}`} value={sale.capital} onChange={(capital) => patch(index, { capital })} hint="es. scarto di emissione" />
                  </div>
                </fieldset>;
              })}</div>
            </details>
          </> : <p className="empty-state">Nessuna vendita. Scegli <b>Vendi</b> su una posizione qui sopra: quantità, prezzo e commissioni si compilano da soli e si possono cambiare.</p>}
        </Card>
      </div>
      <Effect result={result} fresh={fresh} computing={computing} problem={problem} empty={!sales.length} asOf={asOf} />
    </div>
  </div>;
}

/** L'effetto delle vendite: minus prima → dopo, imposte, minus usate e nuove,
 *  poi il dettaglio per vendita. Resta fermo accanto mentre si scorre. */
function Effect({ result, fresh, computing, problem, empty, asOf }: {
  result: SimulationResult | null;
  fresh: boolean;
  computing: boolean;
  problem: string;
  empty: boolean;
  asOf: string;
}) {
  if (empty) {
    return <aside className="card tax-effect" aria-label="Effetto delle vendite">
      <span className="label">Effetto delle vendite</span>
      <p className="small muted">Aggiungi una vendita: l'effetto su minus e imposte compare qui e si aggiorna a ogni modifica.</p>
    </aside>;
  }
  const totals = result?.totals;
  const expiringYear = Number(asOf.slice(0, 4)) - 4;
  const expiringUsed = cents((result?.sales ?? []).reduce((sum, sale) => sum + sale.allocations.filter((item) => item.year != null && item.year <= Number(sale.fiscal_date.slice(0, 4)) - 4).reduce((inner, item) => inner + item.amount, 0), 0));
  return <aside className={`card tax-effect${fresh ? "" : " is-stale"}`} aria-label="Effetto delle vendite" aria-live="polite" aria-busy={computing}>
    <span className="label">Effetto delle vendite{computing ? " · ricalcolo…" : ""}</span>
    {problem ? <p className="error-banner" role="alert">{problem}</p> : null}
    {result && totals ? <>
      <div className="tax-before-after">
        <div><span className="small muted">Minus oggi</span><span className="figure">{formatCurrency(result.before.balance)}</span></div>
        <span className="tax-arrow" aria-hidden="true">→</span>
        <div><span className="small muted">Minus dopo</span><span className="figure">{formatCurrency(result.after.balance)}</span></div>
      </div>
      <div className={`tax-total-block${totals.tax === 0 ? " tax-total-zero" : ""}`}>
        <span className="small muted">Imposte stimate</span>
        <strong className="figure figure-xl">{formatCurrency(totals.tax)}</strong>
        <span className="small muted">{totals.tax === 0 ? totals.used > 0 ? "Le plus sono coperte dalle minus" : "Nessuna plus da tassare" : totals.capital_income > 0 && totals.taxable_26 === 0 ? "sui redditi di capitale, che non si compensano" : "sulla parte di plus non coperta dalle minus"}</span>
      </div>
      <dl className="tax-kv">
        <div><dt>Minus usate</dt><dd className="figure">{formatCurrency(totals.used)}</dd></div>
        {expiringUsed > 0 ? <div className="tax-kv-indent"><dt>di cui in scadenza{expiringYear ? " a fine anno" : ""}</dt><dd className="figure">{formatCurrency(expiringUsed)}</dd></div> : null}
        <div><dt>Nuove minus</dt><dd className="figure">{formatCurrency(totals.generated)}</dd></div>
        <div><dt>Redditi di capitale</dt><dd className="figure">{formatCurrency(totals.capital_income)}</dd></div>
        <div><dt>Imposte evitate</dt><dd className="figure gain">{formatCurrency(cents(totals.used * STANDARD_RATE))}</dd></div>
        <div className="tax-kv-total"><dt>Risultato economico</dt><dd><SignedFigure value={totals.economic_result} /></dd></div>
      </dl>
      <ul className="tax-per-sale">{result.sales.map((sale) => <li key={sale.id}>
        <span>{sale.card_name}</span><span className="figure">{sale.tax ? formatCurrency(sale.tax) : "—"}</span>
        <small>{sale.allocations.length ? `usa ${sale.allocations.map((item) => `${formatCurrency(item.amount)} del ${item.year ?? "?"}`).join(", ")}`
          : sale.generated > 0 ? `${formatCurrency(sale.generated)} di nuove minus`
            : sale.capital_income > 0 ? `${formatCurrency(sale.capital_income)} di reddito di capitale` : "nessun effetto sulle minus"}</small>
      </li>)}</ul>
      {result.incomplete ? <p className="small warn-text">Risultato parziale: controlla gli avvisi dello zainetto e i dati mancanti.</p> : null}
    </> : computing ? <p className="small muted">Calcolo in corso…</p> : null}
    <p className="small muted">Stima in regime amministrato, ricalcolata a ogni modifica. Nessuna vendita viene registrata.</p>
  </aside>;
}

/** Uno scenario salvato si apre già ricalcolato: la striscia confronta con il
 *  risultato del salvataggio, quando i dati di oggi lo cambiano. */
function SavedComparison({ scenario, result, shifted }: { scenario: TaxScenario; result: SimulationResult | null; shifted: boolean }) {
  const saved = scenario.result;
  if (!result) return null;
  const changed = differs(saved.totals.tax, result.totals.tax) || differs(saved.after.balance, result.after.balance);
  if (!changed && !shifted) return null;
  return <WarnStrip tone="info" items={[<>
    <b>Ricalcolato con i dati di oggi.</b> Al salvataggio ({formatDateTime(scenario.updated_at)}): imposte {formatCurrency(saved.totals.tax)}, minus dopo {formatCurrency(saved.after.balance)}.
    {changed ? <> Oggi: imposte {formatCurrency(result.totals.tax)}, minus dopo {formatCurrency(result.after.balance)}.</> : " Il risultato non cambia."}
    {shifted ? ` Le vendite con una data passata sono state spostate al ${formatDate(result.before.as_of)}.` : ""}
    {" "}Aggiorna lo scenario per conservare il nuovo risultato.
  </>]} />;
}

