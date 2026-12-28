import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";

import {
  addCryptoAsset, deleteCryptoAsset, getCryptoAsset, importCryptoPrices, listCryptoAssets, refreshCryptoPrices,
  reviewCryptoAsset, searchCryptoAssets, updateCryptoAsset
} from "../../api/crypto";
import { useAuth } from "../../auth/AuthContext";
import { useConfirm } from "../../components/ConfirmDialog";
import PageSkeleton from "../../components/PageSkeleton";
import SegmentedControl from "../../components/SegmentedControl";
import LineChart from "../../components/charts/LineChart";
import Icon from "../../components/ui/Icon";
import { Card, MeasureStrip, PageHead } from "../../components/ui/Layout";
import { SplitButton } from "../../components/ui/Menu";
import { Pill } from "../../components/ui/Pill";
import SidePanel, { PanelFormActions } from "../../components/ui/SidePanel";
import { NOT_APPLICABLE, errorMessage, formatDate, formatNumber, formatSignedPercent, plural } from "../../lib/format";
import type { CryptoAsset, CryptoKind, CryptoSearchResult, CsvPreview, PriceCheck, SeriesProvider } from "../../types/crypto";
import { AssetCell, KIND_LABELS, formatUsd, priceAge } from "./common";
import { summarizeRefresh } from "./refreshSummary";

const pct = (value: number | null | undefined, decimals = 2) => value == null ? NOT_APPLICABLE : `${formatNumber(value * 100, decimals)} %`;

function CheckPill({ check }: { check: PriceCheck }) {
  switch (check.status) {
    case "ok": return <Pill tone="measured">coincide · scarto {pct(Math.abs(check.gap ?? 0))}</Pill>;
    case "diverge": return <Pill tone="estimate">diverge · {formatSignedPercent((check.gap ?? 0) * 100, 1)} da {plural(check.streak, "giorno", "giorni")}</Pill>;
    case "reviewed": return <Pill tone="neutral" title={`Segnato come controllato fino al ${formatDate(check.reviewed_through)}`}>controllato · {formatSignedPercent((check.gap ?? 0) * 100, 1)}</Pill>;
    case "no_control": return <Pill tone="neutral">nessuna serie di controllo</Pill>;
    case "no_series": return <Pill tone="estimate">nessuna serie</Pill>;
    case "no_data": return <Pill tone="neutral">da scaricare</Pill>;
    default: return <span className="muted">{NOT_APPLICABLE}</span>;
  }
}

/** Il nome della serie in uso: «Excel» quando è la copia dei prezzi dell'Excel. */
function seriesName(asset: CryptoAsset): string {
  if (!asset.series) return "—";
  return asset.series.provider === "manual" && asset.archive?.use === "series" ? "Excel" : asset.series.label;
}

export default function CryptoAssetsPage() {
  const { isAdmin } = useAuth();
  const confirm = useConfirm();
  const [params, setParams] = useSearchParams();
  const [assets, setAssets] = useState<CryptoAsset[] | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [panel, setPanel] = useState<"csv" | "edit" | null>(null);
  const sequence = useRef(0);
  const selectedId = params.get("asset");

  const load = useCallback(async () => {
    const ticket = ++sequence.current;
    try {
      const payload = await listCryptoAssets();
      if (ticket === sequence.current) { setAssets(payload.results); setError(""); }
    } catch (currentError) {
      if (ticket === sequence.current) setError(errorMessage(currentError));
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  function select(id: string | null) {
    const next = new URLSearchParams(params);
    if (id) next.set("asset", id); else next.delete("asset");
    setParams(next, { replace: true });
  }

  async function refresh(full = false) {
    setBusy(true);
    setMessage("");
    setError("");
    try {
      setMessage(summarizeRefresh(await refreshCryptoPrices({ full, force: full })));
      await load();
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setBusy(false);
    }
  }

  async function add(result: CryptoSearchResult) {
    setBusy(true);
    setMessage(`Aggiungo ${result.name} e scarico i prezzi…`);
    setError("");
    try {
      const outcome = await addCryptoAsset(result.fiat_currency ? { fiat_currency: result.fiat_currency } : { coingecko_id: result.coingecko_id });
      const asset = outcome.asset;
      setMessage(outcome.created
        ? `${asset.name} aggiunto: serie in uso ${asset.series ? `${asset.series.label} ${asset.series.symbol}` : "nessuna"}.${outcome.prices ? ` ${summarizeRefresh(outcome.prices)}` : ""}`
        : `${asset.name} è già nell'anagrafica.`);
      await load();
      select(asset.id);
    } catch (currentError) {
      setMessage("");
      setError(errorMessage(currentError));
    } finally {
      setBusy(false);
    }
  }

  if (!assets) {
    return <main className="workspace-page">{error ? <div className="error-banner">{error}</div> : <PageSkeleton tiles={0} rows={6} />}</main>;
  }
  const selected = assets.find((asset) => asset.id === selectedId) ?? null;
  const priced = assets.filter((asset) => asset.kind !== "fiat");

  return <main className="workspace-page crypto-page">
    <section className="page-section">
      <div className="page-band full-bleed">
        <PageHead eyebrow="Cripto" title="Asset e prezzi"
          actions={<>
            <AssetLookup disabled={busy} onPick={(result) => void add(result)} onSelect={(id) => select(id)} />
            {isAdmin ? <button type="button" className="button" disabled={!priced.length} onClick={() => setPanel("csv")}><Icon name="upload" />Prezzi da CSV</button> : null}
            <SplitButton label={busy ? "Aggiorno…" : "Aggiorna prezzi"} icon="refresh" disabled={busy || !priced.length} onClick={() => void refresh()}
              menuLabel="Altre azioni sui prezzi"
              items={[{ label: "Riscarica tutta la storia", hint: "Yahoo dall'inizio, CoinGecko 365 giorni", onSelect: () => void refresh(true) }]} />
          </>} />
      </div>
      {error ? <div className="error-banner">{error}</div> : null}
      {message ? <div className="status-banner">{message}</div> : null}

      <Card title="Anagrafica" aside={<span className="muted">{plural(assets.length, "asset", "asset")} · soglia del controllo 3 % per 3 giorni</span>}>
        {assets.length ? <div className="table-wrap"><table className="data-table crypto-registry">
          <thead><tr><th>Asset</th><th>Identità</th><th>Serie in uso</th><th>Controllo</th><th className="num">Ultimo prezzo</th><th>Marcature</th></tr></thead>
          <tbody>
            {assets.map((asset) => <tr key={asset.id} className={`clickable${asset.id === selected?.id ? " is-selected" : ""}`}
              onClick={() => select(asset.id === selected?.id ? null : asset.id)} data-asset={asset.symbol}>
              <td><AssetCell asset={asset} /></td>
              <td className="mono">{asset.coingecko_id ?? <span className="muted">{asset.fiat_currency}</span>}</td>
              <td>{asset.series ? <>{seriesName(asset)}{asset.series.provider === "manual" ? null : <> · <span className="mono">{asset.series.symbol}</span></>}
                <span className="sub">{asset.control_series ? "controllo: CoinGecko, 365 giorni" : "nessuna serie di controllo"}{asset.archive?.use === "before" ? ` · Excel prima del ${formatDate(asset.archive.until)}` : ""}</span></>
                : asset.kind === "fiat" ? <span className="muted">valuta, nessuna serie</span> : <Pill tone="estimate">nessuna serie</Pill>}</td>
              <td><CheckPill check={asset.check} />
                {asset.check.ratio ? <span className="sub">rapporto con {asset.check.ratio.reference_symbol} {asset.check.ratio.value != null ? formatNumber(asset.check.ratio.value, 4) : NOT_APPLICABLE}{asset.check.ratio.status === "jumps" ? `, salto il ${formatDate(asset.check.ratio.last_jump)}` : ", stabile"}{asset.check.ratio.control_jump_days ? ` · CoinGecko: ${plural(asset.check.ratio.control_jump_days, "salto", "salti")} in un anno` : ""}</span> : null}</td>
              <td className="num">{asset.kind === "fiat" ? NOT_APPLICABLE : formatUsd(asset.current_price ?? asset.last_close)}
                <span className="sub">{asset.current_price != null ? priceAge("coingecko_current", asset.current_at) : asset.last_close_date ? `chiusura del ${formatDate(asset.last_close_date).slice(0, 5)}` : ""}</span></td>
              <td><Marks asset={asset} base={asset.underlying_asset_id ? assets.find((other) => other.id === asset.underlying_asset_id) : undefined} /></td>
            </tr>)}
          </tbody>
        </table></div> : <p className="empty-note">Nessun asset. Cerca nel campo in alto (per esempio «bitcoin») e scegli il risultato: l&apos;identità è l&apos;id CoinGecko, mai il ticker.</p>}
      </Card>

      {selected ? <AssetComparison key={selected.id} asset={selected} isAdmin={isAdmin}
        onChanged={async (text) => { setMessage(text); await load(); }} onError={setError}
        onEdit={() => setPanel("edit")}
        onDelete={async () => {
          const ok = await confirm({ title: "Togli dall'anagrafica", message: `Togliere ${selected.name} dall'anagrafica? Vale per tutti gli utenti; non si può se qualcuno ne ha un saldo.`, confirmLabel: "Togli", danger: true });
          if (!ok) return;
          try { await deleteCryptoAsset(selected.id); select(null); setMessage(`${selected.name} tolto dall'anagrafica.`); await load(); } catch (currentError) { setError(errorMessage(currentError)); }
        }} /> : assets.length ? <p className="card-note">Clic su una riga per confrontare le due serie dei prezzi.</p> : null}
    </section>
    {panel === "csv" ? <CsvPanel assets={priced} initial={selected?.kind !== "fiat" ? selected?.id : undefined} onClose={() => setPanel(null)}
      onDone={async (text) => { setPanel(null); setMessage(text); await load(); }} /> : null}
    {panel === "edit" && selected ? <EditPanel asset={selected} assets={assets ?? []} onClose={() => setPanel(null)}
      onDone={async (text) => { setPanel(null); setMessage(text); await load(); }} /> : null}
  </main>;
}

function Marks({ asset, base }: { asset: CryptoAsset; base?: CryptoAsset }) {
  const marks = [
    base ? `con ${base.symbol}` : null,
    asset.anchor && asset.kind !== "fiat" ? `ancorata ${asset.anchor === "EUR" ? "all'euro" : "al dollaro"}` : null,
    asset.emt_euro ? "moneta elettronica MiCA" : null,
    asset.swap_relevant_from ? `scambio rilevante${asset.swap_relevant_from > "1970-01-01" ? ` dal ${formatDate(asset.swap_relevant_from)}` : ""}` : null,
  ].filter(Boolean);
  return <span className="marks">
    {marks.length ? marks.map((mark) => <span key={mark} className="net-chip">{mark}</span>) : <span className="muted">{NOT_APPLICABLE}</span>}
    <span className="lock" title="Le modifica l'amministratore: valgono per tutti"><Icon name="lock" size={12} /></span>
  </span>;
}

function AssetLookup({ disabled, onPick, onSelect }: { disabled: boolean; onPick: (result: CryptoSearchResult) => void; onSelect: (id: string) => void }) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<CryptoSearchResult[] | null>(null);
  const [error, setError] = useState("");
  const [openMenu, setOpenMenu] = useState(false);

  useEffect(() => {
    const text = query.trim();
    if (text.length < 2) { setResults(null); setError(""); return; }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      searchCryptoAssets(text, controller.signal)
        .then((payload) => { setResults(payload.results); setError(""); })
        .catch((currentError) => { if (!controller.signal.aborted) { setResults([]); setError(errorMessage(currentError)); } });
    }, 350);
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [query]);

  function choose(result: CryptoSearchResult) {
    setOpenMenu(false);
    setQuery("");
    if (result.asset_id) onSelect(result.asset_id); else onPick(result);
  }

  return <div className="lookup" onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node)) setOpenMenu(false); }}>
    <Icon name="search" size={15} />
    <input type="search" value={query} disabled={disabled} placeholder="Aggiungi un asset" aria-label="Cerca un asset su CoinGecko"
      onFocus={() => setOpenMenu(true)} onChange={(event) => { setQuery(event.target.value); setOpenMenu(true); }} />
    {openMenu && (results || error) ? <div className="lookup-menu" role="listbox">
      {error ? <div className="lookup-foot">{error}</div> : null}
      {results?.map((result) => <button key={result.coingecko_id ?? result.fiat_currency} type="button" role="option" aria-selected="false" onClick={() => choose(result)}>
        <span className="asset-badge" aria-hidden="true">{result.symbol.slice(0, 4)}</span>
        <span><b>{result.name}</b> <span className="sub">{result.symbol} · {result.coingecko_id ?? "valuta"}</span></span>
        <span className="sub">{result.asset_id ? "già in anagrafica" : result.market_cap_rank ? `n. ${formatNumber(result.market_cap_rank, 0)}` : ""}</span>
      </button>)}
      {results && !results.length && !error ? <div className="lookup-foot">Nessun risultato.</div> : null}
      {results?.length ? <div className="lookup-foot">Risultati da CoinGecko, ordinati per capitalizzazione</div> : null}
    </div> : null}
  </div>;
}

function AssetComparison({ asset, isAdmin, onChanged, onError, onEdit, onDelete }: {
  asset: CryptoAsset;
  isAdmin: boolean;
  onChanged: (message: string) => Promise<void>;
  onError: (message: string) => void;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const [detail, setDetail] = useState<CryptoAsset | null>(null);
  const [metric, setMetric] = useState<"price" | "gap" | "ratio">("price");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    getCryptoAsset(asset.id, controller.signal).then(setDetail).catch((currentError) => { if (!controller.signal.aborted) onError(errorMessage(currentError)); });
    return () => controller.abort();
  }, [asset, onError]);

  async function run(action: () => Promise<unknown>, text: string) {
    setBusy(true);
    try { await action(); await onChanged(text); } catch (currentError) { onError(errorMessage(currentError)); } finally { setBusy(false); }
  }

  const check = detail?.check ?? asset.check;
  const points = check.points ?? [];
  const hasControl = Boolean(asset.control_series);
  const data = points.map((point) => ({
    date: point.date,
    in_use: point.in_use,
    control: point.control,
    gap: point.gap != null ? point.gap * 100 : null,
    ratio: point.ratio,
    control_ratio: point.control_ratio,
  }));
  const usedLabel = asset.series ? seriesName(asset) : "—";
  const seriesKeys = metric === "price" ? ["in_use", ...(hasControl ? ["control"] : [])] : metric === "gap" ? ["gap"] : ["ratio", ...(hasControl ? ["control_ratio"] : [])];
  const labels = { in_use: usedLabel, control: "CoinGecko", gap: "Scarto di CoinGecko", ratio: usedLabel, control_ratio: "CoinGecko" };

  return <Card className="asset-comparison" title={<>{asset.name} ({asset.symbol}) · {hasControl ? "le due serie a confronto" : "la serie dei prezzi"}</>}
    aside={asset.kind !== "fiat" ? <SegmentedControl small ariaLabel="Grandezza" value={metric} onChange={(value) => setMetric(value as typeof metric)}
      options={[{ value: "price", label: "Prezzo" }, ...(hasControl ? [{ value: "gap", label: "Scarto" }] : []), ...(check.ratio ? [{ value: "ratio", label: `Rapporto con ${check.ratio.reference_symbol}` }] : [])]} /> : undefined}>
    {asset.kind === "fiat" ? <p>Una valuta non ha una serie: l&apos;euro vale 1 €, il dollaro il cambio del giorno.</p> : <>
      <MeasureStrip boxed={false} items={[
        { label: "Scarto oggi", value: check.gap != null ? formatSignedPercent(check.gap * 100, 1) : NOT_APPLICABLE,
          detail: check.gap_date ? `CoinGecko ${(check.gap ?? 0) >= 0 ? "sopra" : "sotto"} ${usedLabel}, il ${formatDate(check.gap_date).slice(0, 5)}` : hasControl ? "serie da scaricare" : "nessuna serie di controllo" },
        { label: "Fuori soglia", value: plural(check.streak, "giorno", "giorni"), detail: check.streak_since ? `di fila, dal ${formatDate(check.streak_since).slice(0, 5)}` : `oltre il ${pct(check.threshold, 0)}` },
        { label: "Ultimi 365 giorni", value: plural(check.flagged_days, "giorno", "giorni"), detail: `fuori soglia, ${plural(check.episodes, "episodio", "episodi")} su ${check.compared_days} confrontati` },
        { label: "Serie in uso", value: usedLabel, detail: asset.series ? `${asset.series.provider === "manual" ? "prezzi caricati" : asset.series.symbol}${check.first_date ? `, dal ${formatDate(check.first_date)}` : ""}` : "nessuna" },
      ]} />
      {asset.archive ? <p className="card-note">Prezzi dell&apos;Excel dal {formatDate(asset.archive.first_date)} al {formatDate(asset.archive.last_date)}: {{
        series: "sono la serie in uso, copiati all'importazione.",
        all: "valgono per il valore di ogni giorno, finché l'asset non ha una serie.",
        before: `valgono per il valore dei giorni prima del ${formatDate(asset.archive.until)}, quando comincia la serie in uso; mai per un rendimento.`,
        unused: "conservati, non usati: Yahoo ha tutta la storia.",
      }[asset.archive.use]}</p> : null}
      {data.length ? <LineChart data={data} symbols={seriesKeys} labels={labels}
        colors={{ in_use: "var(--measured)", control: "var(--chart-crypto)", gap: "var(--chart-crypto)", ratio: "var(--measured)", control_ratio: "var(--chart-crypto)" }}
        suffix={metric === "gap" ? " %" : metric === "price" ? " $" : ""} zeroLine={metric === "gap"} readout height={260}
        legendValue={(_key, value) => metric === "price" ? formatUsd(value) : metric === "gap" ? `${formatNumber(value, 2)} %` : formatNumber(value, 4)}
        ariaLabel={`Prezzi di ${asset.symbol}`} /> : <p className="empty-note">{!detail ? "Carico le serie…" : asset.last_close_date ? `Nessun prezzo negli ultimi 365 giorni: l'ultimo è del ${formatDate(asset.last_close_date)}.` : "Nessun prezzo in cache: usa «Aggiorna prezzi»."}</p>}
      <div className="cmp-actions">
        {isAdmin ? <>
          <span>Quale serie usare?</span>
          <SegmentedControl small ariaLabel="Serie in uso" value={asset.price_provider ?? ""}
            onChange={(value) => void run(() => updateCryptoAsset(asset.id, { price_provider: value as SeriesProvider }), `Serie in uso di ${asset.symbol} cambiata: aggiorna i prezzi se è vuota.`)}
            options={[{ value: "yahoo", label: "Yahoo" }, { value: "coingecko", label: "CoinGecko", disabled: !asset.coingecko_id }, { value: "manual", label: "CSV" }]} />
          {check.status === "diverge" ? <button type="button" className="button" disabled={busy}
            onClick={() => void run(() => reviewCryptoAsset(asset.id), `${asset.symbol} segnato come controllato: l'avviso torna se le serie divergono ancora dopo oggi.`)}>Segna come controllato</button> : null}
          <button type="button" className="button button-quiet" onClick={onEdit}><Icon name="edit" />Modifica</button>
          <button type="button" className="button button-quiet" onClick={onDelete}>Togli dall&apos;anagrafica</button>
        </> : <span className="lock"><Icon name="lock" size={13} />serie e marcature le cambia l&apos;amministratore</span>}
      </div>
    </>}
  </Card>;
}

function EditPanel({ asset, assets, onClose, onDone }: { asset: CryptoAsset; assets: CryptoAsset[]; onClose: () => void; onDone: (message: string) => Promise<void> }) {
  const [kind, setKind] = useState<CryptoKind>(asset.kind);
  const [anchor, setAnchor] = useState(asset.anchor ?? "");
  const [emt, setEmt] = useState(asset.emt_euro);
  const [reference, setReference] = useState(asset.reference_coingecko_id ?? "");
  const [underlying, setUnderlying] = useState(asset.underlying_asset_id ?? "");
  // Un solo livello: la base non si aggrega a sua volta, e chi fa da base non sceglie una base.
  const followers = assets.filter((other) => other.underlying_asset_id === asset.id);
  const bases = assets.filter((other) => other.id !== asset.id && other.kind !== "fiat" && !other.underlying_asset_id);
  const [relevant, setRelevant] = useState(Boolean(asset.swap_relevant_from));
  const [relevantFrom, setRelevantFrom] = useState(asset.swap_relevant_from && asset.swap_relevant_from > "1970-01-01" ? asset.swap_relevant_from : "");
  const [ticker, setTicker] = useState(asset.price_provider === "yahoo" ? asset.price_symbol ?? "" : `${asset.symbol}-USD`);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      await updateCryptoAsset(asset.id, {
        ...(asset.kind !== "fiat" ? { kind } : {}),
        anchor: (anchor || null) as CryptoAsset["anchor"],
        emt_euro: emt,
        reference_coingecko_id: reference.trim() || null,
        ...(underlying !== (asset.underlying_asset_id ?? "") ? { underlying_asset_id: underlying || null } : {}),
        swap_relevant_from: relevant ? relevantFrom || "1970-01-01" : null,
        ...(asset.price_provider === "yahoo" && ticker.trim() !== asset.price_symbol ? { price_provider: "yahoo" as const, price_symbol: ticker.trim() } : {}),
      });
      await onDone(`${asset.name} aggiornato.`);
    } catch (currentError) {
      setError(errorMessage(currentError));
      setSaving(false);
    }
  }

  return <SidePanel title={`Modifica ${asset.name}`} onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit}>
      {asset.kind !== "fiat" ? <label className="field-stack compact-field"><span>Tipo</span>
        <select value={kind} onChange={(event) => setKind(event.target.value as CryptoKind)}>
          {(["coin", "token", "liquid_staking", "stablecoin"] as CryptoKind[]).map((value) => <option key={value} value={value}>{KIND_LABELS[value]}</option>)}
        </select></label> : null}
      <label className="field-stack compact-field"><span>Ancoraggio</span>
        <select value={anchor} onChange={(event) => setAnchor(event.target.value)}>
          <option value="">nessuno</option><option value="EUR">euro</option><option value="USD">dollaro</option>
        </select>
        <small className="field-hint">Per le stablecoin: la valuta a cui il prezzo è legato.</small></label>
      <label className="check-line"><input type="checkbox" checked={emt} onChange={(event) => setEmt(event.target.checked)} />
        <span>Token di moneta elettronica in euro conforme a MiCA (dal 2026 tassato al 26%)</span></label>
      {asset.kind !== "fiat" ? <>
        <label className="check-line"><input type="checkbox" checked={relevant} onChange={(event) => setRelevant(event.target.checked)} />
          <span>Uno scambio da un&apos;altra cripto verso questo asset è fiscalmente rilevante</span></label>
        {relevant ? <label className="field-stack compact-field"><span>Rilevante dal</span>
          <input type="date" value={relevantFrom} onChange={(event) => setRelevantFrom(event.target.value)} />
          <small className="field-hint">Vuoto: da sempre. Per USDC il 30/6/2024, quando si applicano le regole MiCA sui token di moneta elettronica; gli scambi di prima restano non rilevanti.</small></label> : null}
      </> : null}
      <label className="field-stack compact-field"><span>Rapporto da controllare con</span>
        <input value={reference} placeholder="id CoinGecko, per esempio ethereum" onChange={(event) => setReference(event.target.value)} />
        <small className="field-hint">Per un token di liquid staking: il rapporto con l&apos;asset sottostante non può saltare da un giorno all&apos;altro.</small></label>
      {asset.kind !== "fiat" ? <label className="field-stack compact-field"><span>Si aggrega con</span>
        <select value={underlying} disabled={followers.length > 0} onChange={(event) => setUnderlying(event.target.value)}>
          <option value="">nessuno, sta da solo</option>
          {bases.map((other) => <option key={other.id} value={other.id}>{other.symbol} · {other.name}</option>)}
        </select>
        <small className="field-hint">{followers.length
          ? `Fa da base per ${followers.map((other) => other.symbol).join(", ")}: non si aggrega a sua volta.`
          : "La moneta base con cui sommarlo nella Panoramica, vista «Sottostante»: wstETH con ETH, BTCB con BTC. Il fisco resta per asset."}</small></label> : null}
      {asset.price_provider === "yahoo" ? <label className="field-stack compact-field"><span>Ticker Yahoo</span>
        <input className="mono" value={ticker} onChange={(event) => setTicker(event.target.value.toUpperCase())} />
        <small className="field-hint">Cambiandolo, la serie si riscarica con «Aggiorna prezzi».</small></label> : null}
      <p className="panel-note">Queste scelte valgono per tutti gli utenti che hanno l&apos;asset.</p>
      {error ? <div className="error-banner">{error}</div> : null}
      <PanelFormActions submit="Salva" disabled={saving} onCancel={onClose} />
    </form>
  </SidePanel>;
}

function CsvPanel({ assets, initial, onClose, onDone }: { assets: CryptoAsset[]; initial?: string; onClose: () => void; onDone: (message: string) => Promise<void> }) {
  const [assetId, setAssetId] = useState(initial ?? assets[0]?.id ?? "");
  const [content, setContent] = useState("");
  const [fileName, setFileName] = useState("");
  const [preview, setPreview] = useState<CsvPreview | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const asset = assets.find((item) => item.id === assetId);

  async function read(file: File | undefined) {
    setPreview(null);
    setError("");
    if (!file) return;
    const text = await file.text();
    setFileName(file.name);
    setContent(text);
    try { setPreview(await importCryptoPrices(assetId, text, false)); } catch (currentError) { setError(errorMessage(currentError)); }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      const outcome = await importCryptoPrices(assetId, content, true);
      await onDone(`${outcome.rows} prezzi di ${asset?.symbol} salvati dal ${formatDate(outcome.first_date)} al ${formatDate(outcome.last_date)}.`
        + (asset?.price_provider && asset.price_provider !== "manual" ? " La serie in uso resta quella di prima: scegli «CSV» per usarli." : ""));
    } catch (currentError) {
      setError(errorMessage(currentError));
      setSaving(false);
    }
  }

  return <SidePanel title="Prezzi da CSV" onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit}>
      <label className="field-stack compact-field"><span>Asset</span>
        <select value={assetId} onChange={(event) => { setAssetId(event.target.value); setPreview(null); setContent(""); setFileName(""); }}>
          {assets.map((item) => <option key={item.id} value={item.id}>{item.symbol} · {item.name}</option>)}
        </select></label>
      <label className="field-stack compact-field"><span>File CSV</span>
        <input type="file" accept=".csv,.txt,text/csv" onChange={(event) => void read(event.target.files?.[0])} />
        <small className="field-hint">Due colonne, data e prezzo <b>in dollari</b> a fine giornata UTC. Date 2024-01-31 o 31/01/2024; decimali con la virgola o con il punto.</small></label>
      {preview ? <div className="csv-preview">
        <p><b>{fileName}</b>: {plural(preview.rows, "prezzo", "prezzi")}{preview.rows ? `, dal ${formatDate(preview.first_date)} al ${formatDate(preview.last_date)}; ultimo ${formatUsd(preview.last_price)}` : ""}.{preview.skipped_header ? " Intestazione saltata." : ""}</p>
        {preview.error_count ? <ul className="error-list">{preview.errors.map((line) => <li key={line}>{line}</li>)}{preview.error_count > preview.errors.length ? <li>…e altre {preview.error_count - preview.errors.length}</li> : null}</ul> : null}
      </div> : null}
      <p className="panel-note">I prezzi sono condivisi: valgono per tutti gli utenti. Una data già presente si sovrascrive.</p>
      {error ? <div className="error-banner">{error}</div> : null}
      <PanelFormActions submit="Salva i prezzi" disabled={saving || !preview || !preview.rows || preview.error_count > 0} onCancel={onClose} />
    </form>
  </SidePanel>;
}

