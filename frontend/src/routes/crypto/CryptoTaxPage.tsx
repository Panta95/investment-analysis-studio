import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { getCryptoTax, getCryptoTaxAsset } from "../../api/crypto";
import PageSkeleton from "../../components/PageSkeleton";
import SegmentedControl from "../../components/SegmentedControl";
import { SignedFigure } from "../../components/ui/Figure";
import Icon from "../../components/ui/Icon";
import { Card, MeasureStrip, PageHead } from "../../components/ui/Layout";
import SidePanel from "../../components/ui/SidePanel";
import WarnStrip from "../../components/ui/WarnStrip";
import { GuideHelp } from "../../guide/GuideHelp";
import { NOT_APPLICABLE, errorMessage, formatCurrency, formatDate } from "../../lib/format";
import type { TaxAssetLots, TaxAssetRow, TaxOverview, TaxYear } from "../../types/crypto";
import { AssetBadge, AssetCell, formatEurPrice, formatQuantity, priceAge } from "./common";
import { sourceLabel } from "./operations";
import { ValueTaxYearsCard, YearStatePill } from "./ValueTax";
import {
  ThresholdBar, costCheckLine, day, declaredIncome, isDeclared, kindLabel, matchInfo, rateLabel, thresholdBase, warningGroups
} from "./tax";

type View = "years" | "lots";

/**
 * La linguetta Fisco delle cripto (giro C7, mockup docs/design/mockups/cripto-fisco.html):
 * gli anni con plusvalenze, proventi, franchigia e imposta stimata; gli strati
 * LIFO aperti per asset, con valore di oggi e latente. Tutto si ricalcola dal
 * registro a ogni apertura: niente si scrive a mano.
 */
export default function CryptoTaxPage() {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const view: View = params.get("view") === "lots" ? "lots" : "years";
  const assetId = params.get("asset");
  const [data, setData] = useState<TaxOverview | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    getCryptoTax(controller.signal)
      .then((payload) => { setData(payload); setError(""); })
      .catch((currentError) => { if (!controller.signal.aborted) setError(errorMessage(currentError)); });
    return () => controller.abort();
  }, []);

  const setView = (next: View) => setParams(next === "lots" ? { view: "lots" } : {}, { replace: true });
  const openAsset = (id: string | null) => setParams(id ? { view: "lots", asset: id } : { view: "lots" }, { replace: true });

  if (!data) {
    return <main className="workspace-page">{error ? <div className="error-banner">{error}</div> : <PageSkeleton tiles={4} rows={6} />}</main>;
  }

  const empty = data.operations === 0 && data.assets.length === 0;
  const groups = warningGroups(data.warnings);
  const assetRow = assetId ? data.assets.find((row) => row.asset.id === assetId) ?? null : null;

  return <main className="workspace-page crypto-page crypto-tax">
    <section className="page-section">
      <div className="page-band full-bleed">
        <PageHead eyebrow="Cripto" title="Fisco" help={<GuideHelp topic="cripto" />}
          actions={!empty ? <SegmentedControl ariaLabel="Vista" value={view} onChange={(value) => setView(value as View)}
            options={[{ value: "years", label: "Anni" }, { value: "lots", label: "Strati" }]} /> : undefined} />
      </div>
      {error ? <div className="error-banner">{error}</div> : null}

      {empty ? <Card>
        <div className="empty-registry">
          <span className="file-ico"><Icon name="file" size={20} /></span>
          <h2>Il fisco si calcola dal registro</h2>
          <p>Gli strati LIFO, le plusvalenze e i proventi di ogni anno vengono dalle operazioni del registro e dagli strati di apertura. Il registro è vuoto: comincia da <Link to="/crypto/operations">Operazioni</Link>, importando un file nel formato di scambio o registrando le operazioni a mano.</p>
        </div>
      </Card> : <>
        <WarnStrip items={groups.map((group, index) => <>
          {index === 0 ? <b>{data.warning_count === 1 ? "1 avviso del calcolo. " : `${data.warning_count} avvisi del calcolo. `}</b> : null}
          {group.text}{" "}
          {group.years.map((year, position) => <span key={year}>{position ? ", " : ""}<Link to={`/crypto/tax/years/${year}`}>{year}</Link></span>)}
        </>)} />

        {view === "years" ? <YearsView data={data} onLots={() => setView("lots")} onYear={(year) => navigate(`/crypto/tax/years/${year}`)} />
          : <LotsView data={data} onOpen={(id) => openAsset(id)} />}
      </>}
    </section>
    {assetId && view === "lots" ? <AssetLotsPanel assetId={assetId} row={assetRow} onClose={() => openAsset(null)} /> : null}
  </main>;
}

function YearsView({ data, onLots, onYear }: { data: TaxOverview; onLots: () => void; onYear: (year: number) => void }) {
  const check = data.check;
  const balanced = Math.abs(check.difference_eur) < 0.005;
  const notMatching = data.assets.filter((row) => row.match !== "ok");
  const shortCount = notMatching.filter((row) => row.match === "short").length;
  const years = [...data.years].sort((a, b) => b.year - a.year);
  return <>
    <MeasureStrip items={[
      {
        label: "Calcolo dal",
        value: data.start ? formatDate((data.start_local ?? data.start).slice(0, 10)) : "inizio del registro",
        detail: data.opening_lots ? `${data.opening_lots} strati di apertura` : "nessuno strato di apertura",
      },
      {
        label: "Strati aperti",
        value: <>{data.totals.lots.toLocaleString("it-IT")} <span className="muted ctax-of">su {data.totals.assets_with_lots} asset</span></>,
        detail: `costo ${formatCurrency(data.totals.cost_eur)}`,
      },
      {
        label: "Controllo del costo",
        value: balanced ? <span className="status-ok ctax-check"><Icon name="ok" size={14} />torna al centesimo</span>
          : <span className="status-warn">non torna di {formatCurrency(check.difference_eur)}</span>,
        detail: costCheckLine(check),
      },
      {
        label: "Strati e registro",
        value: <>{data.totals.assets_matching} <span className="muted ctax-of">su {data.totals.assets_compared} tornano</span></>,
        detail: notMatching.length
          ? <>{shortCount ? `${shortCount} con una cessione scoperta · ` : ""}{notMatching.length - shortCount ? `${notMatching.length - shortCount} con un saldo diverso · ` : ""}<button type="button" className="link-action" onClick={onLots}>vedi</button></>
          : "le quantità degli strati sono quelle del registro",
      },
    ]} />

    <Card title="Anno per anno" aside={<span className="muted">clic su un anno per il dettaglio</span>}>
      <div className="table-wrap"><table className="data-table ctax-years-table">
        <thead><tr>
          <th>Anno</th><th>Stato</th><th className="num">Cessioni</th><th className="num">Plusvalenze</th><th className="num">Minusvalenze</th>
          <th className="num">Proventi</th><th>Franchigia</th><th className="num">Riporti</th><th className="num">Imposta stimata</th>
        </tr></thead>
        <tbody>{years.map((year) => <YearRow key={year.year} year={year} onOpen={() => onYear(year.year)} />)}</tbody>
      </table></div>
      <p className="card-note">Plusvalenze e minusvalenze sono le cessioni rilevanti (vendite, pagamenti in cripto, scambi verso un asset «scambio rilevante»); i proventi sono staking, interessi, airdrop e cashback dichiarati. Il ricalcolo usa le regole e i prezzi dell&apos;app; il dichiarato resta quello congelato. L&apos;imposta è una stima: le minusvalenze si riportano per quattro anni.</p>
    </Card>

    <ValueTaxYearsCard years={data.value_tax} onYear={onYear} />
  </>;
}

function YearRow({ year, onOpen }: { year: TaxYear; onOpen: () => void }) {
  const declared = declaredIncome(year);
  const incomeDiffers = declared != null && Math.abs(declared - year.income_eur) >= 0.005;
  const base = thresholdBase(year);
  const left = year.carried_left.reduce((sum, item) => sum + item.eur, 0);
  return <tr className="clickable" onClick={onOpen} tabIndex={0} onKeyDown={(event) => { if (event.key === "Enter") onOpen(); }}>
    <td className="figure ctax-year">{year.year}</td>
    <td><YearStatePill state={{ status: isDeclared(year) ? "closed" : "open", origin: year.declared?.origin ?? null }} /></td>
    <td className="num">{year.disposals}</td>
    <td className="num">{formatCurrency(year.gains_eur)}</td>
    <td className="num">{formatCurrency(year.losses_eur)}</td>
    <td className="num"><span className="ctax-twin">
      <span>{formatCurrency(year.income_eur)}</span>
      {declared != null ? <span className={`sub${incomeDiffers ? " ctax-diff" : ""}`}>dichiarato {formatCurrency(declared)}</span> : null}
      {year.unvalued ? <span className="sub ctax-diff">+ {year.unvalued} da valutare</span> : null}
    </span></td>
    <td>{year.threshold != null ? <ThresholdBar base={base} threshold={year.threshold} passed={year.threshold_passed} />
      : <span className="muted small">nessuna</span>}</td>
    <td className="num">{year.carried_used_eur || left ? <span className="ctax-twin">
      {year.carried_used_eur ? <span>usati {formatCurrency(year.carried_used_eur)}</span> : null}
      {left ? <span className="sub">da riportare {formatCurrency(left)}</span> : null}
    </span> : NOT_APPLICABLE}</td>
    <td className="num"><span className="ctax-twin">
      <span>{formatCurrency(year.tax_estimate_eur)}</span>
      <span className="sub">{year.threshold != null && !year.threshold_passed ? "sotto la franchigia" : rateLabel(year)}</span>
    </span></td>
  </tr>;
}

function LotsView({ data, onOpen }: { data: TaxOverview; onOpen: (id: string) => void }) {
  // Asset senza strati, senza costo e con il registro a zero: resti di asset
  // chiusi, non dicono niente.
  const rows = data.assets.filter((row) => row.lots > 0 || row.match !== "ok" || row.orphan_cost_eur);
  const hidden = data.assets.length - rows.length;
  return <Card title="Strati aperti per asset"
    aside={<span className="muted">{data.totals.lots.toLocaleString("it-IT")} strati · costo {formatCurrency(data.totals.cost_eur)} · LIFO sull&apos;insieme delle venue</span>}>
    <div className="table-wrap"><table className="data-table ctax-lots-table">
      <thead><tr>
        <th>Asset</th><th className="num">Strati</th><th className="num">Quantità</th><th className="num">Costo</th><th className="num">Prezzo medio</th>
        <th className="num">Valore oggi</th><th className="num">Latente <span className="ctax-soon-tag">stima</span></th><th>Strati e registro</th>
      </tr></thead>
      <tbody>{rows.map((row) => <LotsRow key={row.asset.id} row={row} onOpen={() => onOpen(row.asset.id)} />)}</tbody>
      <tfoot><tr>
        <td>Totale</td><td className="num">{data.totals.lots.toLocaleString("it-IT")}</td><td />
        <td className="num">{formatCurrency(data.totals.cost_eur)}</td><td />
        <td className="num">{formatCurrency(data.totals.value_eur)}</td>
        <td className="num"><SignedFigure value={data.totals.latent_eur} /></td>
        <td className="small muted">{data.totals.assets_matching} su {data.totals.assets_compared} tornano</td>
      </tr></tfoot>
    </table></div>
    <p className="card-note">Valore e latente sono una stima, al prezzo della Panoramica: il latente è il valore di oggi meno il costo degli strati, e diventa plusvalenza solo con una cessione rilevante. Le quote di pool non si valorizzano: portano il costo delle monete versate fino al prelievo.
      {data.totals.unpriced ? ` ${data.totals.unpriced === 1 ? "Un asset senza prezzo resta" : `${data.totals.unpriced} asset senza prezzo restano`} fuori dai totali.` : ""}
      {hidden ? ` ${hidden === 1 ? "Un asset" : `${hidden} asset`} senza strati e con il registro a zero non ${hidden === 1 ? "è" : "sono"} in tabella.` : ""}</p>
  </Card>;
}

function LotsRow({ row, onOpen }: { row: TaxAssetRow; onOpen: () => void }) {
  const match = matchInfo(row);
  const priced = row.value_eur != null;
  return <tr className="clickable" onClick={onOpen} tabIndex={0} onKeyDown={(event) => { if (event.key === "Enter") onOpen(); }} data-asset={row.asset.symbol}>
    <td><AssetCell asset={row.asset} sub={row.pool_share ? "quota di pool" : row.asset.symbol} /></td>
    <td className="num">{row.lots}</td>
    <td className="num figure" title={row.quantity}>{formatQuantity(row.quantity)}</td>
    <td className="num">{formatCurrency(row.cost_eur)}{row.orphan_cost_eur ? <span className="sub">+ {formatCurrency(row.orphan_cost_eur)} senza quantità</span> : null}</td>
    <td className="num">{row.average_eur != null && !row.pool_share ? formatEurPrice(row.average_eur) : NOT_APPLICABLE}</td>
    <td className="num">{row.pool_share ? <span className="muted small">non si valorizza</span> : priced ? formatCurrency(row.value_eur) : <span className="muted">n.d.</span>}
      {priced && row.lots ? <span className={`sub${row.price_stale ? " age-old" : ""}`}>{formatEurPrice(row.price_eur)} · {priceAge(row.price_source, row.price_at)}</span>
        : !priced && !row.pool_share ? <span className="sub">nessun prezzo</span> : null}</td>
    <td className="num">{priced && row.lots ? <SignedFigure value={row.latent_eur} /> : NOT_APPLICABLE}</td>
    <td>{match.ok ? <span className="status-ok">torna</span> : <><span className="status-warn">{match.label}</span><span className="sub">{match.detail}</span></>}</td>
  </tr>;
}

function AssetLotsPanel({ assetId, row, onClose }: { assetId: string; row: TaxAssetRow | null; onClose: () => void }) {
  const [data, setData] = useState<TaxAssetLots | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    getCryptoTaxAsset(assetId, controller.signal)
      .then(setData)
      .catch((currentError) => { if (!controller.signal.aborted) setError(errorMessage(currentError)); });
    return () => controller.abort();
  }, [assetId]);
  const asset = data?.asset ?? row?.asset;
  return <SidePanel wide onClose={onClose}
    title={asset ? <span className="ctax-panel-title"><AssetBadge asset={asset} size={22} />{asset.symbol} · strati</span> : "Strati"}
    footer={<>
      <span className="op-footer-note">{data ? `${data.lots.length} strati · ` : ""}gli strati vengono dal registro: per correggerli si corregge un&apos;operazione</span>
      <Link className="button" to={`/crypto/operations?asset=${encodeURIComponent(assetId)}`}>Operazioni di {asset?.symbol ?? "questo asset"}</Link>
    </>}>
    {error ? <div className="error-banner">{error}</div> : null}
    {row ? <dl className="op-kv ctax-panel-kv">
      <div><dt>Quantità</dt><dd className="figure" title={row.quantity}>{formatQuantity(row.quantity)}</dd></div>
      <div><dt>Costo</dt><dd className="figure">{formatCurrency(row.cost_eur)}</dd></div>
      <div><dt>Prezzo medio</dt><dd className="figure">{row.average_eur != null ? formatEurPrice(row.average_eur) : NOT_APPLICABLE}</dd></div>
      <div><dt>Latente</dt><dd>{row.latent_eur != null && row.lots ? <SignedFigure value={row.latent_eur} /> : NOT_APPLICABLE}</dd></div>
    </dl> : null}
    {data && (data.short !== "0" || data.orphan_cost_eur) ? <p className="note-box warn"><Icon name="warn" size={16} /><span>
      {data.short !== "0" ? `Ceduto oltre gli strati per ${formatQuantity(data.short)}: la parte scoperta ha avuto costo zero. ` : ""}
      {data.orphan_cost_eur ? `${formatCurrency(data.orphan_cost_eur)} di costo restano senza quantità (commissioni che hanno azzerato l'asset).` : ""}
    </span></p> : null}
    {!data && !error ? <p className="muted">Calcolo gli strati…</p> : null}
    {data ? data.lots.length ? <table className="data-table compact-table ctax-lot-table">
      <thead><tr><th>Strato</th><th className="num">Quantità</th><th className="num">Costo</th></tr></thead>
      <tbody>{data.lots.map((lot) => <tr key={lot.id}>
        <td>
          <b className="figure">{day(lot.acquired_at)}</b>
          <span className="sub">nato da: {lot.origin.operation_id
            ? <>{kindLabel(lot.origin.kind)} · {sourceLabel(lot.origin.source ?? "manual")}{lot.origin.source_ref ? ` · ${lot.origin.source_ref}` : ""}</>
            : <>strato di apertura{lot.origin.source_ref ? ` · ${lot.origin.source_ref}` : ""}</>}</span>
          {lot.adjusted_by.map((item, index) => <span key={`a${index}`} className="sub ctax-consumed">
            rettificato da: rettifica di costo del {day(item.at)} · {item.cost_eur >= 0 ? "+" : "−"}{formatCurrency(Math.abs(item.cost_eur))}
          </span>)}
          {lot.consumed_by.map((item, index) => <span key={index} className="sub ctax-consumed">
            consumato da: {item.role === "fee" && item.kind !== "fee" ? `commissione di ${kindLabel(item.kind).toLowerCase()}` : kindLabel(item.kind)} del {day(item.at)} · −{formatQuantity(item.quantity)} · {item.role === "fee" ? "il costo torna sullo strato più recente" : `costo ${formatCurrency(item.cost_eur)}`}
          </span>)}
        </td>
        <td className="num figure" title={lot.quantity}>{formatQuantity(lot.quantity)}
          {lot.initial_quantity !== lot.quantity ? <span className="sub">di {formatQuantity(lot.initial_quantity)}</span> : null}</td>
        <td className="num">{formatCurrency(lot.cost_eur)}{lot.price_eur != null ? <span className="sub">{formatEurPrice(lot.price_eur)}</span> : null}</td>
      </tr>)}</tbody>
    </table> : <p className="muted">Nessuno strato aperto.</p> : null}
  </SidePanel>;
}
