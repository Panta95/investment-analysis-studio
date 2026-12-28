import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { getCryptoHistory, getCryptoOverview, refreshCryptoPrices } from "../../api/crypto";
import Caveat from "../../components/Caveat";
import LineChart from "../../components/charts/LineChart";
import PageSkeleton from "../../components/PageSkeleton";
import SegmentedControl from "../../components/SegmentedControl";
import { DeltaChip, SignedFigure } from "../../components/ui/Figure";
import Icon from "../../components/ui/Icon";
import { Card, MeasureStrip, PageHead } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import Spark from "../../components/ui/Spark";
import StackBar from "../../components/ui/StackBar";
import WarnStrip from "../../components/ui/WarnStrip";
import { GuideHelp } from "../../guide/GuideHelp";
import { todayIsoDate } from "../../lib/dates";
import { historyPeriods, periodStart, type HistoryPeriod } from "../../lib/historyViews";
import { NOT_APPLICABLE, errorMessage, formatCurrency, formatDate, formatNumber, formatPercent, formatTime, plural } from "../../lib/format";

const share = (value: number) => formatPercent(value * 100, 1);
import type { AssetGroup, AssetPosition, CryptoHistory, CryptoKind, CryptoOverview } from "../../types/crypto";
import { AssetCell, COMPARTMENT_LABELS, CUSTODY_LABELS, KIND_LABELS, NETWORK_LABELS, formatEurPrice, formatQuantity, formatUsd, priceAge } from "./common";
import { summarizeRefresh } from "./refreshSummary";

type Grouping = "asset" | "underlying" | "kind";

const KIND_ORDER: CryptoKind[] = ["coin", "token", "liquid_staking", "stablecoin", "fiat"];
const PERIODS = historyPeriods(["1m", "3m", "1y", "max"]);
const SPARK_DAYS = 91;
const VALUE = "Valore";

/**
 * Panoramica delle cripto: valore, dove stanno, per asset, andamento. Stessa
 * forma del Patrimonio. L'andamento viene dalle fotografie giornaliere dei
 * saldi e comincia dalla prima: la storia di prima arriva con il registro.
 */
export default function CryptoOverviewPage() {
  const [overview, setOverview] = useState<CryptoOverview | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [grouping, setGrouping] = useState<Grouping>("asset");
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [history, setHistory] = useState<CryptoHistory | null>(null);
  const [registryHistory, setRegistryHistory] = useState<CryptoHistory | null>(null);
  const [curveSource, setCurveSource] = useState<"snapshots" | "registry">("snapshots");
  const [period, setPeriod] = useState<HistoryPeriod>("max");
  const sequence = useRef(0);

  const load = useCallback(async () => {
    const ticket = ++sequence.current;
    try {
      // Tutta la storia in una volta: un punto al giorno, e i periodi la tagliano qui.
      const [payload, curve, fromRegistry] = await Promise.all([
        getCryptoOverview(), getCryptoHistory().catch(() => null), getCryptoHistory(undefined, undefined, "registry").catch(() => null)
      ]);
      if (ticket === sequence.current) { setOverview(payload); setHistory(curve); setRegistryHistory(fromRegistry); setError(""); }
    } catch (currentError) {
      if (ticket === sequence.current) setError(errorMessage(currentError));
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function refresh() {
    setBusy(true);
    setMessage("");
    try {
      const report = await refreshCryptoPrices();
      setMessage(summarizeRefresh(report));
      await load();
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setBusy(false);
    }
  }

  if (!overview) {
    return <main className="workspace-page">{error ? <div className="error-banner">{error}</div> : <PageSkeleton tiles={4} rows={6} />}</main>;
  }

  const total = overview.total_eur;
  const empty = overview.assets.length === 0;
  const activeVenues = overview.venues.filter((venue) => !venue.archived);
  const toggle = (key: string) => setOpen((current) => {
    const next = new Set(current);
    if (next.has(key)) next.delete(key); else next.add(key);
    return next;
  });

  return <main className="workspace-page crypto-page">
    <section className="page-section">
      <div className="page-band full-bleed">
        <PageHead eyebrow="Cripto" title="Panoramica" help={<GuideHelp topic="cripto" />}
          badges={<>
            {overview.balances_day ? <Pill tone="neutral" title="Data dell'ultima fotografia dei saldi">Saldi del <span className="figure">{formatDate(overview.balances_day).slice(0, 5)}</span></Pill> : null}
            {overview.prices_at ? <Pill tone="measured" title="Prezzo corrente di CoinGecko più recente">Prezzi alle <span className="figure">{formatTime(overview.prices_at)}</span></Pill> : null}
          </>}
          actions={<button type="button" className="button" disabled={busy} onClick={() => void refresh()}>
            <Icon name="refresh" />{busy ? "Aggiorno…" : "Aggiorna prezzi"}
          </button>} />
      </div>
      {error ? <div className="error-banner">{error}</div> : null}
      {message ? <div className="status-banner">{message}</div> : null}
      <WarnStrip items={overview.alerts.map((alert) => alert.message)}
        action={overview.alerts.length ? (overview.alerts.some((alert) => alert.code === "crypto.key_expiring")
          ? <Link className="link-action" to={`/crypto/venues?venue=${overview.alerts.find((alert) => alert.code === "crypto.key_expiring")?.venue_id ?? ""}`}>Wallet ed exchange</Link>
          : overview.alerts.some((alert) => alert.code.startsWith("crypto.read") || alert.code.endsWith("_unrecognized"))
          ? <Link className="link-action" to="/crypto/checks">Verifiche</Link>
          : <Link className="link-action" to="/crypto/assets">Asset e prezzi</Link>) : undefined} />

      {empty ? <Card title="Per cominciare">
        <ol className="crypto-steps">
          <li>In <Link to="/crypto/venues">Wallet ed exchange</Link> aggiungi un wallet: l&apos;xpub di un conto Bitcoin o un indirizzo EVM, Solana o Cosmos. L&apos;app ne legge i saldi dalla catena, e le monete trovate entrano nell&apos;anagrafica.</li>
          <li>Collega gli exchange (Bybit EU, OKX EEA) con una chiave API in sola lettura: l&apos;app legge i saldi dello spot.</li>
          <li>Per ciò che non si legge (TON, THORChain, Nexo e Nexo Pro) crea una venue manuale e dichiara le quantità; gli asset si aggiungono prima in <Link to="/crypto/assets">Asset e prezzi</Link>.</li>
          <li>Torna qui: il valore è quantità per prezzo per cambio, asset per asset. Con le Automazioni accese prezzi e saldi si aggiornano da soli ogni giorno.</li>
        </ol>
      </Card> : <>
        <div className="crypto-hero">
          <Card className="crypto-value">
            <span className="label">Valore delle cripto</span>
            <span className="figure figure-hero sans-figure">{formatCurrency(total)}</span>
            <span className="crypto-value-sub">
              {overview.change_pct != null ? <><DeltaChip value={overview.change_pct * 100} title="Dal prezzo alle 00:00 UTC di oggi" /> da ieri · <SignedFigure value={overview.change_eur} /></> : <span className="muted">variazione da ieri {NOT_APPLICABLE}</span>}
              {overview.total_usd != null ? <> · in dollari <b className="figure">{formatNumber(overview.total_usd, 2)} $</b> al cambio <b className="figure">{formatNumber(overview.usd_rate, 4)}</b></> : null}
            </span>
            {sparkValues(history).length > 1
              ? <div className="crypto-spark"><Spark values={sparkValues(history)} height={110} area label="Valore degli ultimi tre mesi" /></div>
              : <p className="card-note">L&apos;andamento si disegna dal secondo giorno di fotografie dei saldi.</p>}
          </Card>
          <Card className="crypto-where" title="Dove stanno">
            <StackBar label="Dove stanno le cripto" legend="both" parts={[
              { key: "self", label: CUSTODY_LABELS.self, value: overview.custody.self, color: "var(--chart-crypto)" },
              { key: "platform", label: CUSTODY_LABELS.platform, value: overview.custody.platform, color: "var(--chart-cash)" },
            ]} />
            <ul className="venue-mini">
              {activeVenues.filter((venue) => venue.balances_day || venue.value_eur).slice(0, 5).map((venue) => <li key={venue.id}>
                <span>{venue.name}</span>
                <span className={`src ${venue.kind === "manual" ? "manual" : "read"}`}>{venue.balances_day ? `${venue.kind === "manual" ? "dichiarato" : "letto"} il ${formatDate(venue.balances_day).slice(0, 5)}` : "vuota"}</span>
                <b className="figure">{formatCurrency(venue.value_eur)}</b>
              </li>)}
            </ul>
            <Link className="link-action" to="/crypto/venues">Tutti i wallet e gli exchange</Link>
          </Card>
        </div>

        <MeasureStrip items={[
          { label: "Asset valorizzati", value: `${overview.assets_priced} su ${overview.assets_total}`,
            detail: overview.assets_priced < overview.assets_total ? "chi non ha prezzo resta fuori" : "tutti con un prezzo" },
          { label: "Venue", value: String(overview.venues_total), detail: overview.balances_day ? `ultimo saldo del ${formatDate(overview.balances_day)}` : "nessun saldo" },
          { label: "Stablecoin e valute", value: formatCurrency(overview.stable_eur), detail: total ? `${share(overview.stable_eur / total)} del valore` : NOT_APPLICABLE },
          { label: "Costo di carico", value: NOT_APPLICABLE, detail: "arriva con il registro delle operazioni" },
        ]} />

        <Card title="Per asset" aside={<>
          <SegmentedControl small ariaLabel="Raggruppa" value={grouping} onChange={(value) => setGrouping(value as Grouping)}
            options={[{ value: "asset", label: "Asset" }, { value: "underlying", label: "Sottostante" }, { value: "kind", label: "Tipo" }]} />
          <span className="muted">Clic su una riga per vedere dove sta</span>
        </>}>
          <div className="table-wrap"><table className="data-table crypto-assets-table">
            <thead><tr>
              <th aria-hidden="true" /><th>Asset</th><th className="num">Quantità</th><th className="num">Prezzo</th>
              <th className="num">Da ieri</th><th className="num">Valore</th><th className="num">Peso</th>
            </tr></thead>
            <tbody>
              {grouping === "asset"
                ? overview.assets.map((row) => <AssetRows key={row.asset.id} row={row} open={open.has(row.asset.id)} onToggle={() => toggle(row.asset.id)} />)
                : grouping === "underlying" ? overview.groups.map((group) => {
                  const rows = group.asset_ids.map((id) => overview.assets.find((row) => row.asset.id === id)).filter((row): row is AssetPosition => Boolean(row));
                  if (rows.length === 1 && rows[0].asset.id === group.asset.id) {
                    return <AssetRows key={group.asset.id} row={rows[0]} open={open.has(group.asset.id)} onToggle={() => toggle(group.asset.id)} />;
                  }
                  const key = `group:${group.asset.id}`;
                  return <GroupRows key={key} group={group} rows={rows} open={open.has(key)} onToggle={() => toggle(key)} isOpen={(id) => open.has(id)} toggle={toggle} />;
                })
                : KIND_ORDER.map((kind) => {
                  const rows = overview.assets.filter((row) => row.asset.kind === kind);
                  if (!rows.length) return null;
                  const value = rows.reduce((sum, row) => sum + (row.value_eur ?? 0), 0);
                  return <Fragment key={kind}>
                    <tr className="group-row"><td /><td colSpan={4}>{KIND_LABELS[kind]}<span className="sub">{plural(rows.length, "asset", "asset")}</span></td>
                      <td className="num">{formatCurrency(value)}</td><td className="num">{total ? share(value / total) : NOT_APPLICABLE}</td></tr>
                    {rows.map((row) => <AssetRows key={row.asset.id} row={row} open={open.has(row.asset.id)} onToggle={() => toggle(row.asset.id)} />)}
                  </Fragment>;
                })}
            </tbody>
            <tfoot><tr>
              <td /><td>Totale</td><td /><td />
              <td className="num">{overview.change_pct != null ? <DeltaChip value={overview.change_pct * 100} /> : NOT_APPLICABLE}</td>
              <td className="num">{formatCurrency(total)}</td><td className="num">{total ? "100 %" : NOT_APPLICABLE}</td>
            </tr></tfoot>
          </table></div>
        </Card>

        <HistoryCard history={curveSource === "registry" && registryHistory?.first_day ? registryHistory : history} period={period} onPeriod={setPeriod}
          source={registryHistory?.first_day ? curveSource : null} onSource={setCurveSource} />
      </>}
    </section>
  </main>;
}

function WeightCell({ weight }: { weight: number | null }) {
  if (weight == null) return <>{NOT_APPLICABLE}</>;
  return <span className="weight-cell"><span className="weight-track"><span style={{ width: `${Math.min(weight * 100, 100)}%` }} /></span>
    <span className="weight-value">{share(weight)}</span></span>;
}

/** Un sottostante con i suoi asset: una riga sola, che si apre sugli asset del gruppo. */
function GroupRows({ group, rows, open, onToggle, isOpen, toggle }: {
  group: AssetGroup;
  rows: AssetPosition[];
  open: boolean;
  onToggle: () => void;
  isOpen: (id: string) => boolean;
  toggle: (id: string) => void;
}) {
  const symbols = rows.map((row) => row.asset.symbol).join(", ");
  return <>
    <tr className={`clickable group-head${open ? " is-open" : ""}`} onClick={onToggle} data-group={group.asset.symbol}>
      <td className="caret-cell"><button type="button" className="caret-button" aria-expanded={open} aria-label={`Asset del gruppo ${group.asset.symbol}`}
        onClick={(event) => { event.stopPropagation(); onToggle(); }}><Icon name={open ? "down" : "right"} size={14} /></button></td>
      <td><AssetCell asset={group.asset} sub={`${plural(rows.length, "asset", "asset")}: ${symbols}${group.unpriced ? ` · ${group.unpriced} senza prezzo` : ""}`} /></td>
      <td className="num figure" title={group.quantity_equivalent ?? undefined}>
        {group.quantity_equivalent != null ? `≈ ${formatQuantity(group.quantity_equivalent)}` : NOT_APPLICABLE}
        <span className="sub">equivalenti in {group.asset.symbol}</span></td>
      <td className="num">{group.price_eur != null ? formatEurPrice(group.price_eur) : NOT_APPLICABLE}<span className="sub">prezzo di {group.asset.symbol}</span></td>
      <td className="num">{NOT_APPLICABLE}</td>
      <td className="num">{group.value_eur != null ? formatCurrency(group.value_eur) : NOT_APPLICABLE}</td>
      <td className="num"><WeightCell weight={group.weight} /></td>
    </tr>
    {open ? rows.map((row) => <AssetRows key={row.asset.id} row={row} member groupValue={group.value_eur ?? 0}
      open={isOpen(row.asset.id)} onToggle={() => toggle(row.asset.id)} />) : null}
  </>;
}

function AssetRows({ row, open, onToggle, member = false, groupValue }: {
  row: AssetPosition;
  open: boolean;
  onToggle: () => void;
  /** Dentro un gruppo per sottostante: rientrata, con la quota del gruppo al posto del peso. */
  member?: boolean;
  groupValue?: number;
}) {
  const priced = row.value_eur != null;
  return <>
    <tr className={`clickable${member ? " member-row" : ""}${priced ? "" : " is-muted"}${open ? " is-open" : ""}`} onClick={onToggle} data-asset={row.asset.symbol}>
      <td className="caret-cell"><button type="button" className="caret-button" aria-expanded={open} aria-label={`Dove sta ${row.asset.symbol}`}
        onClick={(event) => { event.stopPropagation(); onToggle(); }}><Icon name={open ? "down" : "right"} size={14} /></button></td>
      <td><AssetCell asset={row.asset} /></td>
      <td className="num figure" title={row.quantity}>{formatQuantity(row.quantity)}</td>
      <td className="num">
        {priced ? formatEurPrice(row.price_eur) : <span className="muted">n.d.</span>}
        <span className={`sub${row.price_stale || !priced ? " age-old" : ""}`}>
          {row.price_usd != null && row.asset.kind !== "fiat" ? `${formatUsd(row.price_usd)} · ` : ""}{priced ? priceAge(row.price_source, row.price_at) : "nessun prezzo: carica un CSV"}
        </span>
      </td>
      <td className="num">{row.change_pct != null ? <DeltaChip value={row.change_pct * 100} /> : NOT_APPLICABLE}</td>
      <td className="num">{priced ? formatCurrency(row.value_eur) : <Pill tone="estimate">escluso</Pill>}</td>
      <td className="num">{groupValue != null
        ? <span className="muted">{groupValue && row.value_eur != null ? `${share(row.value_eur / groupValue)} del gruppo` : NOT_APPLICABLE}</span>
        : <WeightCell weight={row.weight} />}</td>
    </tr>
    {open ? row.venues.map((venue) => <tr key={`${venue.venue_id}-${venue.network ?? ""}-${venue.compartment}`} className={`venue-row${member ? " is-nested" : ""}`}>
      <td /><td>{venue.venue_name}<span className="sub">{venue.network ? NETWORK_LABELS[venue.network] ?? venue.network : COMPARTMENT_LABELS[venue.compartment]} · {venue.source === "manual" ? "dichiarato" : "letto"} il {formatDate(venue.observed_at.slice(0, 10))}</span></td>
      <td className="num figure" title={venue.quantity}>{formatQuantity(venue.quantity)}</td><td /><td />
      <td className="num">{venue.value_eur != null ? formatCurrency(venue.value_eur) : NOT_APPLICABLE}</td>
      <td className="num muted">{row.value_eur ? `${share((venue.value_eur ?? 0) / row.value_eur)} dell'asset` : ""}</td>
    </tr>) : null}
  </>;
}

function sparkValues(history: CryptoHistory | null): number[] {
  return (history?.points ?? []).slice(-SPARK_DAYS).map((point) => point.value_eur);
}

/** L'andamento dalle fotografie (dal primo giorno letto) o dal registro (tutta la storia). */
function HistoryCard({ history, period, onPeriod, source, onSource }: {
  history: CryptoHistory | null;
  period: HistoryPeriod;
  onPeriod: (period: HistoryPeriod) => void;
  /** null: il registro è vuoto e la scelta non c'è. */
  source: "snapshots" | "registry" | null;
  onSource: (source: "snapshots" | "registry") => void;
}) {
  const start = periodStart(period, todayIsoDate());
  const rows = (history?.points ?? [])
    .filter((point) => !start || point.date >= start)
    .map((point) => ({ date: point.date, [VALUE]: point.value_eur }));
  const fromRegistry = history?.source === "registry";
  return <Card title="Andamento" className="crypto-history" aside={<>
    {source ? <SegmentedControl small ariaLabel="Da dove" value={source} onChange={(value) => onSource(value as "snapshots" | "registry")}
      options={[{ value: "snapshots", label: "Dalle fotografie" }, { value: "registry", label: "Dal registro" }]} /> : null}
    <SegmentedControl small ariaLabel="Periodo" value={period}
      onChange={(value) => onPeriod(value as HistoryPeriod)} options={PERIODS.map((option) => ({ value: option.key, label: option.label }))} />
  </>}>
    {rows.length > 1
      ? <LineChart data={rows} symbols={[VALUE]} colors={{ [VALUE]: "var(--chart-crypto)" }} suffix=" €" height={300} ariaLabel="Andamento del valore delle cripto" />
      : <div className="empty-chart">{history?.first_day ? "Un giorno solo finora: la curva si disegna dal secondo giorno di fotografie." : "Nessuna fotografia dei saldi."}</div>}
    {history?.first_day ? <p className="history-note">{fromRegistry
      ? <>Dal <strong>registro delle operazioni</strong>: le quantità rigiocate dalla prima operazione, il <strong>{formatDate(history.first_day)}</strong>,
        venue archiviate comprese, al prezzo di chiusura delle 24:00 UTC di ogni giorno. Oggi coincide con la Panoramica solo se il registro torna con i
        saldi letti (pagina Verifiche). Gli asset senza prezzo restano fuori, con un avviso.</>
      : <>Dalle <strong>fotografie giornaliere</strong> dei saldi: la curva parte il <strong>{formatDate(history.first_day)}</strong>, giorno della prima
        lettura o dichiarazione, e non prima. Ogni giorno vale l&apos;ultimo saldo noto di ogni venue, al prezzo di chiusura delle 24:00 UTC; oggi
        il prezzo di adesso.{source ? " La storia precedente si vede «Dal registro»." : " La storia precedente si vede con il registro delle operazioni."}</>}
    </p> : null}
    {(history?.warnings ?? []).map((warning) => <Caveat kind="limit" key={warning}>{warning}</Caveat>)}
  </Card>;
}
