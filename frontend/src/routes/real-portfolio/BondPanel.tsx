import { FormEvent, useEffect, useState } from "react";
import { getBondAnalysis, previewBondSale } from "../../api/portfolios";
import CollapsiblePanel from "../../components/CollapsiblePanel";
import DecimalField from "../../components/DecimalField";
import StatGrid from "../../components/StatGrid";
import StatTile from "../../components/StatTile";
import { todayIsoDate } from "../../lib/dates";
import { errorMessage, formatCurrency, formatDate, formatNumber, formatPercent } from "../../lib/format";
import { parseDecimal } from "../../lib/transactionEntry";
import type { BondAnalysis, BondSalePreview, BondYields } from "../../types/bonds";
import type { PositionPerformance } from "../../types/wealth";

const percent = (value: number | null | undefined) => value == null ? "n.d." : formatPercent(value * 100);

function YieldDetail({ yields }: { yields: BondYields | null }) {
  if (!yields) return <>Servono cedola, frequenza e scadenza nella scheda.</>;
  return <>lordo {percent(yields.gross)} · netto senza imposta sulla plus {percent(yields.net_without_gain_tax)}</>;
}

/**
 * Un'obbligazione in portafoglio: quanto rende al prezzo pagato e cosa
 * succede vendendola prima della scadenza. Il calcolatore non registra niente.
 */
export default function BondPanel({ portfolioId, positions }: { portfolioId: string; positions: PositionPerformance[] }) {
  const bonds = positions.filter(position => position.instrument_type === "bond" && position.quantity > 0);
  const [cardId, setCardId] = useState(bonds[0]?.card_id ?? "");
  const selected = bonds.find(position => position.card_id === cardId) ?? bonds[0];
  const [analysis, setAnalysis] = useState<BondAnalysis | null>(null);
  const [sale, setSale] = useState({ quantity: "", price: "", trade_date: todayIsoDate(), fees: "0" });
  const [preview, setPreview] = useState<BondSalePreview | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!selected) return;
    let stale = false;
    setAnalysis(null); setPreview(null); setError("");
    setSale(current => ({ ...current, quantity: String(selected.quantity), price: selected.last_price == null ? "" : String(selected.last_price) }));
    getBondAnalysis(portfolioId, selected.card_id)
      .then(result => { if (!stale) setAnalysis(result); })
      .catch(cause => { if (!stale) setError(errorMessage(cause)); });
    return () => { stale = true; };
  }, [portfolioId, selected?.card_id]);

  if (!selected) return null;

  async function simulate(event: FormEvent) {
    event.preventDefault();
    const values = { quantity: parseDecimal(sale.quantity), price: parseDecimal(sale.price), fees: sale.fees.trim() ? parseDecimal(sale.fees) : 0 };
    if (![values.quantity, values.price, values.fees].every(Number.isFinite)) {
      setError("Controlla nominale, prezzo e commissioni: sono numeri.");
      return;
    }
    setBusy(true); setError("");
    try {
      setPreview(await previewBondSale(portfolioId, selected!.card_id, { ...values, trade_date: sale.trade_date }));
    } catch (cause) { setError(errorMessage(cause)); setPreview(null); }
    finally { setBusy(false); }
  }

  const gain = preview ? preview.fiscal_result >= 0 : true;
  return <CollapsiblePanel panelId="bond-yield-sale" className="bond-panel" title="Obbligazione: rendimento e vendita" summary={selected.card_name ?? selected.card_id}>
    {bonds.length > 1 && <label className="field-stack compact-field">
      <span>Obbligazione</span>
      <select value={selected.card_id} onChange={event => setCardId(event.target.value)}>
        {bonds.map(position => <option key={position.card_id} value={position.card_id}>{position.card_name ?? position.card_id}</option>)}
      </select>
    </label>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {analysis && <>
      <StatGrid>
        <StatTile label="Netto a scadenza della posizione" value={percent(analysis.position_net_yield)}
          detail={`Acquisti in carico, ciascuno al suo prezzo e alla sua data · aliquota ${formatPercent(analysis.tax_rate, 1)}`} />
        <StatTile label={`Netto comprando oggi a ${formatNumber(analysis.current_price, 3)}`} value={percent(analysis.current?.net)}
          detail={analysis.current ? <><YieldDetail yields={analysis.current} /> · duration {formatNumber(analysis.current.modified_duration)}</> : `Prezzo del ${formatDate(analysis.current_price_date)}`} />
      </StatGrid>
      <div className="table-scroll">
        <table className="metrics-table compact-table">
          <thead><tr><th>Acquisto</th><th className="num">Nominale</th><th className="num">Prezzo</th><th className="num">Lordo a scadenza</th><th className="num">Netto a scadenza</th></tr></thead>
          <tbody>{analysis.purchases.map(purchase => <tr key={purchase.transaction_id}>
            <td>{formatDate(purchase.trade_date)}</td>
            <td className="num">{formatNumber(purchase.quantity, 0)}</td>
            <td className="num">{formatNumber(purchase.price, 3)}</td>
            <td className="num">{percent(purchase.yields?.gross)}</td>
            <td className="num">{percent(purchase.yields?.net)}</td>
          </tr>)}</tbody>
        </table>
      </div>
      {analysis.warnings.map(warning => <p className="automation-warning" key={warning}>{warning}</p>)}
    </>}

    <form className="form-grid" onSubmit={event => void simulate(event)}>
      <DecimalField label="Nominale da vendere" name="bond-sale-quantity" value={sale.quantity} onChange={quantity => setSale(current => ({ ...current, quantity }))} />
      <DecimalField label="Prezzo di vendita (secco)" name="bond-sale-price" value={sale.price} onChange={price => setSale(current => ({ ...current, price }))} />
      <label className="field-stack compact-field"><span>Data dell'ordine</span><input type="date" required min={todayIsoDate()} value={sale.trade_date} onChange={event => setSale(current => ({ ...current, trade_date: event.target.value }))} /></label>
      <DecimalField label="Commissioni (€)" name="bond-sale-fees" value={sale.fees} onChange={fees => setSale(current => ({ ...current, fees }))} />
      <div className="action-row"><button className="cta-button inline-cta" type="submit" disabled={busy}>{busy ? "Calcolo…" : "Simula la vendita"}</button></div>
    </form>

    {preview && <>
      <StatGrid>
        <StatTile elevated highlight label={gain ? "Plusvalenza" : "Minusvalenza"} value={formatCurrency(Math.abs(preview.fiscal_result))}
          detail={gain
            ? `Imposta ${formatCurrency(preview.gain_tax)} al ${formatPercent(preview.tax_rate, 1)}`
            : `Nello zainetto ${formatCurrency(preview.loss_carried)}${preview.loss_weight < 1 ? ` (${formatPercent(preview.loss_weight * 100)}, titolo di Stato)` : ""}, compensabile con plus future`} />
        <StatTile label="Prezzo di pareggio" value={formatNumber(preview.break_even_price, 3)}
          detail="Sopra questo prezzo la vendita dà una plus, sotto una minus" />
        <StatTile label="Incasso netto vendendo" value={formatCurrency(preview.net_cash)}
          detail={`Regolamento ${formatDate(preview.settlement_date)} · ricavo ${formatCurrency(preview.proceeds)} + rateo netto ${formatCurrency(preview.accrued - preview.accrued_tax)}`} />
        {preview.hold && <StatTile label={`Tenendo fino al ${formatDate(preview.hold.maturity_date)}`} value={formatCurrency(preview.hold.net_cash)}
          detail={`${preview.hold.coupons} cedole nette ${formatCurrency(preview.hold.coupons_net)} + rimborso ${formatCurrency(preview.hold.redemption)}, netto di imposte · vendendo rinunci a un netto di ${percent(preview.hold.net_yield_given_up?.net)} annuo`} />}
      </StatGrid>
      <p className="muted-paragraph">
        Carico {formatCurrency(preview.cost_basis)} per {formatNumber(preview.quantity, 0)} di nominale.
        {preview.issue_discount == null
          ? " Scarto di emissione non calcolato: manca l'emissione nella scheda."
          : ` Scarto di emissione maturato nel possesso ${formatCurrency(preview.issue_discount)}: è reddito di capitale (imposta ${formatCurrency(preview.issue_discount_tax)}) e non entra nella plus/minus.`}
        {" "}Stima: la banca calcola sui suoi dati di carico.
      </p>
      {preview.wallet && (preview.wallet.error
        ? <p className="automation-warning">Zainetto: {preview.wallet.error}</p>
        : preview.wallet.totals && <p className="muted-paragraph">
          Con lo zainetto: imposta {formatCurrency(preview.wallet.totals.tax)}, minus pregresse usate {formatCurrency(preview.wallet.totals.used)}, minus nuove {formatCurrency(preview.wallet.totals.generated)}{preview.wallet.incomplete ? " (calcolo incompleto: controlla la Fiscalità)" : ""}.
        </p>)}
    </>}
  </CollapsiblePanel>;
}
