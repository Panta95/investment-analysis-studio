import { Fragment, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { cryptoTaxYearExportUrl, getCryptoTaxYear, reopenCryptoTaxYear } from "../../api/crypto";
import { useConfirm } from "../../components/ConfirmDialog";
import PageSkeleton from "../../components/PageSkeleton";
import { SignedFigure } from "../../components/ui/Figure";
import Icon from "../../components/ui/Icon";
import { Card, MeasureStrip, PageHead } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import { GuideHelp } from "../../guide/GuideHelp";
import { NOT_APPLICABLE, errorMessage, formatCurrency, plural } from "../../lib/format";
import type { TaxEffect, TaxYearDetail } from "../../types/crypto";
import { formatQuantity } from "./format";
import { SUBTYPE_LABELS } from "./operations";
import { ThresholdBar, day, declaredIncome, kindLabel, originText, rateLabel, registryLink, thresholdBase } from "./tax";
import { CloseYearPanel, ProspectusCard, YearStatePill } from "./ValueTax";

/** I proventi che non vengono dall'Excel né dalla mano: trovati negli estratti. */
const FROM_STATEMENTS = (source: string | null) => Boolean(source && source !== "excel" && source !== "manual");

/** Un anno del fisco: numeri, cessioni con gli strati consumati, proventi, uscite, avvisi. */
export default function CryptoTaxYearPage() {
  const { year: raw } = useParams();
  const year = Number(raw);
  const navigate = useNavigate();
  const [data, setData] = useState<TaxYearDetail | null>(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [closing, setClosing] = useState(false);
  const confirm = useConfirm();

  useEffect(() => {
    const controller = new AbortController();
    setData(null);
    setOpen(null);
    getCryptoTaxYear(year, controller.signal)
      .then((payload) => { setData(payload); setError(""); })
      .catch((currentError) => { if (!controller.signal.aborted) setError(errorMessage(currentError)); });
    return () => controller.abort();
  }, [year]);

  const reopen = async () => {
    const confirmed = await confirm({
      title: `Riapri il ${year}`,
      message: `I numeri congelati alla chiusura si tolgono e il ${year} torna al ricalcolo, che cambia con il registro e i prezzi. Si può richiudere.`,
      confirmLabel: "Riapri",
    });
    if (!confirmed) return;
    try {
      setData(await reopenCryptoTaxYear(year));
      setError("");
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  };

  if (!data) {
    return <main className="workspace-page">{error ? <div className="error-banner">{error}</div> : <PageSkeleton tiles={4} rows={6} />}</main>;
  }

  const summary = data.summary;
  const position = data.years.indexOf(year);
  const previous = position > 0 ? data.years[position - 1] : null;
  const next = position >= 0 && position < data.years.length - 1 ? data.years[position + 1] : null;
  const declared = summary ? declaredIncome(summary) : null;
  const excluded = [...data.disposals, ...data.income].filter((effect) => effect.excluded);
  const fromStatements = data.income.filter((effect) => FROM_STATEMENTS(effect.source)).length;

  return <main className="workspace-page crypto-page crypto-tax">
    <section className="page-section">
      <div className="page-band full-bleed">
        <PageHead back={{ to: "/crypto/tax", label: "Fisco" }} eyebrow="Cripto · fisco" title={String(year)} help={<GuideHelp topic="cripto" />}
          badges={<>
            <YearStatePill state={data.state} estimate={data.prospectus?.estimate} />
            {data.state.status === "closed" ? <span className="muted small">numeri congelati {data.state.origin === "excel" ? "dall'Excel" : `il ${day(data.state.closed_at)}`}</span> : null}
          </>}
          actions={<>
            {previous ? <button type="button" className="button button-quiet" onClick={() => navigate(`/crypto/tax/years/${previous}`)}><Icon name="left" size={14} />{previous}</button> : null}
            {next ? <button type="button" className="button button-quiet" onClick={() => navigate(`/crypto/tax/years/${next}`)}>{next}<Icon name="right" size={14} /></button> : null}
            <a className="button" href={cryptoTaxYearExportUrl(year)} download><Icon name="download" size={14} />Scarica l&apos;anno (CSV)</a>
            {data.state.reopenable ? <button type="button" className="button" onClick={reopen}><Icon name="undo" size={14} />Riapri l&apos;anno</button> : null}
            {data.state.status === "open" ? <button type="button" className="button button-primary" disabled={!data.state.closable}
              title={data.state.closable ? undefined : `Dal 1° gennaio ${year + 1}`} onClick={() => setClosing(true)}><Icon name="lock" size={14} />Chiudi l&apos;anno</button> : null}
          </>} />
      </div>
      {error ? <div className="error-banner">{error}</div> : null}

      {!summary ? <Card><p className="muted">Nessuna operazione nel {year}.</p></Card> : <>
        <MeasureStrip items={[
          {
            label: "Plusvalenze nette",
            value: <SignedFigure value={summary.net_eur} />,
            detail: `${formatCurrency(summary.gains_eur)} plus · ${formatCurrency(summary.losses_eur)} minus · ${plural(summary.disposals, "cessione", "cessioni")}`,
          },
          {
            label: "Proventi",
            value: formatCurrency(summary.income_eur),
            detail: <>{declared != null ? `dichiarato ${formatCurrency(declared)} · ` : ""}{plural(summary.income_count, "accredito valutato", "accrediti valutati")}{summary.unvalued ? <span className="ctax-diff"> · {summary.unvalued} da valutare</span> : null}</>,
          },
          summary.threshold != null
            ? { label: "Franchigia", value: <ThresholdBar base={thresholdBase(summary)} threshold={summary.threshold} passed={summary.threshold_passed} />,
              detail: summary.threshold_passed ? "superata: tutto imponibile" : "non superata: nessuna imposta" }
            : { label: "Aliquota", value: rateLabel(summary), detail: "nessuna franchigia" },
          {
            label: "Imposta stimata",
            value: formatCurrency(summary.tax_estimate_eur),
            detail: summary.carried_used_eur ? `usate minusvalenze riportate per ${formatCurrency(summary.carried_used_eur)}` : "stima: l'app prepara i numeri, non la dichiarazione",
          },
          {
            label: "Costo uscito",
            value: formatCurrency(summary.cost_exited_eur),
            detail: data.exits.length ? `${data.exits.length} uscite senza cessione` : "nessuna uscita",
          },
        ]} />

        <div className="ctax-two">
          <Card title="Cessioni" aside={data.disposals.length ? <span className="muted">{data.disposals.length} · clic per gli strati consumati</span> : undefined}>
            {data.disposals.length ? <div className="table-wrap"><table className="data-table ctax-disposals">
              <thead><tr><th className="caret-cell" aria-hidden="true" /><th>Data</th><th>Operazione</th><th className="num">Corrispettivo</th><th className="num">Costo</th><th className="num">Risultato</th></tr></thead>
              <tbody>{data.disposals.map((effect) => {
                const isOpen = open === effect.operation_id;
                const toggle = () => setOpen(isOpen ? null : effect.operation_id);
                return <Fragment key={effect.operation_id}>
                  <tr className={`clickable${isOpen ? " is-open" : ""}`} onClick={toggle}>
                    <td className="caret-cell"><button type="button" className="caret-button" aria-expanded={isOpen} aria-label={isOpen ? "Chiudi gli strati" : "Apri gli strati consumati"}
                      onClick={(event) => { event.stopPropagation(); toggle(); }}><Icon name={isOpen ? "down" : "right"} size={14} /></button></td>
                    <td className="small">{day(effect.at)}</td>
                    <td>{kindLabel(effect.kind)} · {movement(effect)}<span className="sub">{disposalNote(effect)}</span></td>
                    <td className="num">{effect.proceeds_eur != null ? formatCurrency(effect.proceeds_eur) : NOT_APPLICABLE}</td>
                    <td className="num">{formatCurrency(effect.cost_basis_eur)}</td>
                    <td className="num">{effect.excluded ? <Pill tone="neutral">escluso</Pill> : <SignedFigure value={effect.result_eur} />}</td>
                  </tr>
                  {isOpen ? <tr className="detail-row"><td /><td colSpan={5}><ConsumedLots effect={effect} /></td></tr> : null}
                </Fragment>;
              })}</tbody>
            </table></div> : <p className="muted small">Nessuna cessione rilevante nell&apos;anno: gli scambi fra cripto non rilevanti spostano il costo, non danno risultato.</p>}
          </Card>

          <div className="ctax-stack">
            <Card title="Proventi" aside={<span className="muted">{plural(data.income.length, "accredito", "accrediti")}</span>}>
              <IncomeTable income={data.income} />
              {fromStatements ? <p className="card-note">{fromStatements === 1 ? "Un accredito viene" : `${fromStatements} accrediti vengono`} dagli estratti degli exchange, non dall&apos;Excel.</p> : null}
            </Card>
            <Card title="Costo uscito">
              {data.exits.length ? <table className="data-table compact-table"><tbody>{data.exits.map((effect) => <tr key={effect.operation_id}>
                <td>{day(effect.at)} · {kindLabel(effect.kind, effect.subtype)}
                  <span className="sub">{effect.consumed.map((item) => `${formatQuantity(item.quantity)} ${item.asset}`).join(" · ")}{effect.source_ref ? ` · ${originText(effect.source, effect.source_ref)}` : ""}</span></td>
                <td className="num">{formatCurrency(effect.cost_exited_eur)}</td>
              </tr>)}</tbody></table> : <p className="muted small">Nessuna uscita senza cessione (truffa, rettifica in meno «il costo esce»).</p>}
            </Card>
            {data.cost_adjustments.length ? <Card title="Rettifiche di costo">
              <table className="data-table compact-table"><tbody>{data.cost_adjustments.map((effect) => {
                const link = registryLink(effect);
                return <tr key={effect.operation_id}>
                  <td>{day(effect.at)} · {effect.cost_shift.map((item) => item.asset).join(", ")}
                    <span className="sub">sugli strati aperti, per quantità{link ? <> · <Link to={link}>nel registro</Link></> : null}</span></td>
                  <td className="num">{effect.cost_shift.map((item) => <span key={item.asset} className="ctax-twin"><SignedFigure value={item.cost_eur} /></span>)}</td>
                </tr>;
              })}</tbody></table>
            </Card> : null}
            <Card title="Esclusioni">
              {excluded.length ? <table className="data-table compact-table"><tbody>{excluded.map((effect) => <tr key={effect.operation_id}>
                <td>{day(effect.at)} · {kindLabel(effect.kind, effect.subtype)}<span className="sub">{effect.exclusion?.reason || "senza motivo"}</span></td>
                <td className="num">{effect.kind === "reward" ? formatCurrency(effect.income_eur ?? 0) : <SignedFigure value={(effect.proceeds_eur ?? 0) - (effect.cost_basis_eur ?? 0)} />}</td>
              </tr>)}</tbody></table> : <p className="muted small">Nessuna. Un&apos;operazione si esclude dal registro, con un motivo: il fatto resta, cambia il trattamento.</p>}
            </Card>
          </div>
        </div>

        {data.prospectus ? <ProspectusCard prospectus={data.prospectus} /> : null}

        <Card title="Avvisi del calcolo" aside={<span className="muted">{data.warnings.length ? `${data.warnings.length} nell'anno` : "nessuno"}</span>}>
          {data.warnings.length ? <table className="data-table compact-table ctax-warnings"><tbody>{data.warnings.map((warning, index) => {
            const link = registryLink(warning);
            return <tr key={`${warning.operation_id}-${index}`}>
              <td className="small ctax-warning-day">{day(warning.at)}</td>
              <td>{warning.message}<span className="sub">{kindLabel(warning.kind)}{warning.source ? ` · ${originText(warning.source, warning.source_ref)}` : ""}</span></td>
              <td className="ctax-link">{link ? <Link className="link-action" to={link}>Apri nel registro</Link> : null}</td>
            </tr>;
          })}</tbody></table> : <p className="muted small">Il calcolo dell&apos;anno non ha avvisi.</p>}
        </Card>
      </>}
    </section>
    {closing ? <CloseYearPanel data={data} onClose={() => setClosing(false)} onClosed={(detail) => { setData(detail); setClosing(false); }} /> : null}
  </main>;
}

/** «0,65 USDT → euro»: cosa esce e cosa entra in una cessione. */
function movement(effect: TaxEffect): string {
  const out = [...new Set(effect.consumed.filter((item) => item.role === "out").map((item) => item.asset))];
  const into = [...new Set(effect.created.map((item) => item.asset))];
  const left = out.length ? out.join(" + ") : "cripto";
  if (effect.kind === "spend") return `${left}, senza contropartita`;
  if (effect.subtype === "payment") return `${left} per un pagamento`;
  return `${left} → ${into.length ? into.join(" + ") : "euro"}`;
}

function disposalNote(effect: TaxEffect): string {
  const parts: string[] = [];
  if (effect.subtype) parts.push(SUBTYPE_LABELS[effect.subtype] ?? effect.subtype);
  if (effect.kind === "swap") parts.push("scambio rilevante");
  if (effect.excluded && effect.exclusion?.reason) parts.push(`escluso: ${effect.exclusion.reason}`);
  if (effect.source) parts.push(originText(effect.source, effect.source_ref));
  return parts.join(" · ");
}

function ConsumedLots({ effect }: { effect: TaxEffect }) {
  if (!effect.consumed.length) return <p className="muted small">Nessuno strato consumato: la quantità era oltre gli strati.</p>;
  const link = registryLink(effect);
  return <div className="ctax-consumed-lots">
    <table className="ctax-mini"><tbody>{effect.consumed.map((item, index) => <tr key={index}>
      <td>strato del {day(item.acquired_at)}{item.role === "fee" ? " · commissione" : ""}</td>
      <td className="num">{formatQuantity(item.quantity)} {item.asset}</td>
      <td className="num">costo {formatCurrency(item.cost_eur)}</td>
    </tr>)}</tbody></table>
    {effect.warnings.map((warning) => <p key={warning} className="small status-warn">{warning}</p>)}
    {link ? <Link className="link-action" to={link}>Apri nel registro</Link> : null}
  </div>;
}

function IncomeTable({ income }: { income: TaxEffect[] }) {
  if (!income.length) return <p className="muted small">Nessun provento nell&apos;anno.</p>;
  const groups = new Map<string, { count: number; value: number; unvalued: number; statements: number; undeclared: number }>();
  for (const effect of income) {
    const key = effect.subtype ?? "altro";
    const group = groups.get(key) ?? { count: 0, value: 0, unvalued: 0, statements: 0, undeclared: 0 };
    group.count += 1;
    group.value += effect.income_eur ?? 0;
    if (effect.income_eur == null && !effect.excluded && effect.warnings.some((item) => item.startsWith("crypto.value_missing"))) group.unvalued += 1;
    else if (effect.income_eur == null) group.undeclared += 1;
    if (FROM_STATEMENTS(effect.source)) group.statements += 1;
    groups.set(key, group);
  }
  const rows = [...groups.entries()].sort((a, b) => b[1].value - a[1].value);
  return <table className="data-table compact-table">
    <thead><tr><th>Tipo</th><th className="num">Accrediti</th><th className="num">Valore</th></tr></thead>
    <tbody>{rows.map(([key, group]) => <tr key={key}>
      <td>{key === "altro" ? "Altro" : (SUBTYPE_LABELS[key] ?? key).replace(/^./, (letter) => letter.toUpperCase())}
        {group.statements || group.unvalued || group.undeclared ? <span className="sub">{[
          group.statements ? `${group.statements} dagli estratti` : "",
          group.unvalued ? `${group.unvalued} da valutare` : "",
          group.undeclared ? `${group.undeclared} non dichiarati o esclusi, costo zero` : "",
        ].filter(Boolean).join(" · ")}</span> : null}</td>
      <td className="num">{group.count}</td>
      <td className="num">{formatCurrency(group.value)}</td>
    </tr>)}</tbody>
  </table>;
}
