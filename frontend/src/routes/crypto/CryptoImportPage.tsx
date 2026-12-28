import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import {
  addCryptoImportAsset, chooseCryptoImport, commitCryptoImport, discardCryptoImport, getCryptoImport, getCryptoOperationOptions,
  listCryptoImports, undoCryptoImport, uploadCryptoImport
} from "../../api/crypto";
import { ApiError } from "../../api/http";
import { useConfirm } from "../../components/ConfirmDialog";
import PageSkeleton from "../../components/PageSkeleton";
import SegmentedControl from "../../components/SegmentedControl";
import Icon from "../../components/ui/Icon";
import { Card, MeasureStrip, PageHead } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import SidePanel from "../../components/ui/SidePanel";
import { useAuth } from "../../auth/AuthContext";
import { NOT_APPLICABLE, errorMessage, formatCurrency, formatDate, formatDateTime } from "../../lib/format";
import type { ImportBatch, ImportChoices, ImportDraft, ImportPreview, ImportPrices, ImportRow, OperationKind, OperationOptions, PriceEffect } from "../../types/crypto";
import { AssetBadge } from "./common";
import { KIND_INFO, dayAndTime, signedQuantity, sourceLabel } from "./operations";

const YEAR_COLUMNS: [string, string][] = [
  ["buy", "Acquisti"], ["swap", "Scambi"], ["transfer", "Trasferimenti"], ["reward", "Proventi"],
  ["fee", "Commissioni"], ["adjustment", "Rettifiche"], ["other", "Altro"],
];
const STATUS: Record<ImportRow["status"], [string, string]> = {
  new: ["status-new", "nuova"], changed: ["status-warn", "cambiata"], same: ["muted", "già presente"],
  kept: ["muted", "presente · tua versione"], error: ["status-error", "errore"],
};

export default function CryptoImportPage() {
  const navigate = useNavigate();
  const confirm = useConfirm();
  const { canDelete } = useAuth();
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [batches, setBatches] = useState<ImportBatch[] | null>(null);
  const [options, setOptions] = useState<OperationOptions | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [result, setResult] = useState<{ summary: Record<string, number>; batch: ImportBatch } | null>(null);
  const [history, setHistory] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  const refreshBatches = useCallback(async () => {
    const list = await listCryptoImports();
    setBatches(list.results);
    return list.results;
  }, []);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const [list, extra] = await Promise.all([refreshBatches(), getCryptoOperationOptions()]);
        if (!alive) return;
        setOptions(extra);
        const draft = list.find((batch) => batch.status === "draft");
        if (draft) setPreview(await getCryptoImport(draft.id));
      } catch (currentError) {
        if (alive) setError(errorMessage(currentError));
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => { alive = false; };
  }, [refreshBatches]);

  async function act(key: string, action: () => Promise<ImportPreview | void>) {
    setBusy(key);
    setError("");
    try {
      const next = await action();
      if (next) setPreview(next);
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setBusy(null);
    }
  }

  async function upload(file: File) {
    await act("upload", async () => {
      const content = await file.text();
      const next = await uploadCryptoImport(file.name, content);
      await refreshBatches();
      return next;
    });
  }

  const choose = (choices: ImportChoices) => {
    if (!preview) return;
    void act("choose", () => chooseCryptoImport(preview.batch.id, choices));
  };

  /** Uno per volta. Il piano gratuito di CoinGecko concede una trentina di
   *  chiamate al minuto e ogni asset ne chiede alcune: alla risposta «troppe
   *  richieste» si aspetta un minuto e si riprende dallo stesso asset. */
  async function addAll(draft: ImportDraft) {
    if (!preview) return;
    const pending = draft.assets.filter((item) => item.action === "add");
    setError("");
    for (const [index, asset] of pending.entries()) {
      setBusy(`asset:${asset.key}`);
      for (let attempt = 0; ; attempt += 1) {
        try {
          setNotice(`Aggiungo ${asset.symbol} da CoinGecko (${index + 1} di ${pending.length}), con logo e prezzi storici…`);
          setPreview(await addCryptoImportAsset(preview.batch.id, asset.key));
          break;
        } catch (currentError) {
          const limited = currentError instanceof ApiError && (currentError.status === 429 || /troppe richieste/i.test(currentError.message));
          if (!limited || attempt >= 3) {
            setError(`${asset.symbol}: ${errorMessage(currentError)}`);
            setNotice("");
            setBusy(null);
            return;
          }
          setNotice(`CoinGecko chiede una pausa: riprendo da ${asset.symbol} fra un minuto (${index} di ${pending.length} aggiunti).`);
          await new Promise((resolve) => window.setTimeout(resolve, 62_000));
        }
      }
    }
    setNotice(`${pending.length} asset aggiunti da CoinGecko.`);
    setBusy(null);
  }

  async function commit() {
    if (!preview) return;
    setBusy("commit");
    setError("");
    try {
      const outcome = await commitCryptoImport(preview.batch.id);
      setResult(outcome);
      setPreview(null);
      await refreshBatches();
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setBusy(null);
    }
  }

  async function discard() {
    if (!preview) return;
    const ok = await confirm({ title: "Scartare la bozza?", message: "Il file caricato e le scelte fatte si perdono; il registro non cambia.", confirmLabel: "Scarta", danger: true });
    if (!ok) return;
    await act("discard", async () => {
      await discardCryptoImport(preview.batch.id);
      setPreview(null);
      await refreshBatches();
    });
  }

  async function undo(batch: ImportBatch) {
    const ok = await confirm({
      title: "Annullare l'importazione?",
      message: `Si tolgono le ${batch.operations ?? 0} operazioni di «${batch.filename ?? "registro"}», le venue e gli asset creati che non servono più, e tornano gli strati e gli anni di prima.`,
      confirmLabel: "Annulla l'importazione",
      danger: true,
    });
    if (!ok) return;
    setBusy(`undo:${batch.id}`);
    try {
      await undoCryptoImport(batch.id);
      await refreshBatches();
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setBusy(null);
    }
  }

  if (loading) return <main className="workspace-page"><PageSkeleton tiles={4} rows={6} /></main>;

  const draft = preview?.draft ?? null;
  const step = result ? 3 : draft ? 2 : 1;
  const previous = (batches ?? []).filter((batch) => batch.status !== "draft");
  return <main className="workspace-page crypto-page crypto-import">
    <section className="page-section">
      <div className="page-band full-bleed">
        <PageHead back={{ to: "/crypto/operations", label: "Operazioni" }} eyebrow="Cripto · Operazioni"
          title="Importa il registro"
          badges={preview ? <Pill tone="neutral" plain>bozza del {dayAndTime(preview.batch.created_at).day.slice(0, 5)}</Pill> : null}
          actions={<>
            <button type="button" className="button" onClick={() => setHistory(true)}><Icon name="history" />Importazioni precedenti <Pill tone="neutral" plain>{previous.length}</Pill></button>
            {preview ? <button type="button" className="button button-quiet" disabled={busy !== null} onClick={() => void discard()}>Scarta la bozza</button> : null}
          </>} />
      </div>
      <ol className="import-steps" aria-label="Passi dell'importazione">
        {["Carica il file", "Controlla", "Registra"].map((label, index) => <li key={label}
          className={index + 1 < step ? "done" : index + 1 === step ? "now" : undefined} aria-current={index + 1 === step ? "step" : undefined}>
          <span className="mark">{index + 1 < step ? "✓" : index + 1}</span>{label}
        </li>)}
      </ol>
      {error ? <div className="error-banner">{error}</div> : null}
      {notice ? <div className="status-banner" role="status">{notice}</div> : null}

      {step === 1 ? <Card>
        <div className="upload-card">
          <span className="file-ico"><Icon name="file" size={20} /></span>
          <div>
            <h2>Scegli il file del registro</h2>
            <p className="muted">Un file JSON nel formato di scambio <span className="mono">crypto-registry/1</span>: lo scrive lo script di conversione dell'Excel (<span className="mono">tools/crypto/excel_to_registry.py</span>) e l'esportazione di questa pagina. Niente entra nel registro prima della conferma: fino ad allora è una bozza che si può lasciare e riprendere.</p>
          </div>
          <input ref={fileInput} type="file" accept=".json,application/json" hidden onChange={(event) => {
            const file = event.target.files?.[0];
            event.target.value = "";
            if (file) void upload(file);
          }} />
          <button type="button" className="button button-primary" disabled={busy === "upload"} onClick={() => fileInput.current?.click()}>
            <Icon name="upload" />{busy === "upload" ? "Lettura…" : "Scegli il file"}
          </button>
        </div>
      </Card> : null}

      {step === 3 && result ? <Card title="Importazione registrata">
        <MeasureStrip boxed={false} items={[
          { label: "Operazioni nuove", value: result.summary.created ?? 0 },
          { label: "Aggiornate dal file", value: result.summary.updated ?? 0 },
          { label: "Venue · asset creati", value: `${result.summary.venues ?? 0} · ${result.summary.assets ?? 0}` },
          { label: "Proventi valutati", value: result.summary.valued ?? 0 },
        ]} />
        <p className="card-note">Finché non modifichi le operazioni importate, l'importazione si annulla in blocco da «Importazioni precedenti».
          {result.summary.lots ? ` Conservati ${result.summary.lots} strati di apertura` : ""}{result.summary.years ? ` e ${result.summary.years} anni dichiarati, per il motore dei giri C7 e C8.` : result.summary.lots ? "." : ""}
          {result.summary.relevance ? ` «Scambio rilevante dal» del file applicato a ${result.summary.relevance} asset che non l'avevano.` : ""}
          {result.summary.prices_assets ? ` Salvati ${result.summary.prices_rows?.toLocaleString("it-IT")} prezzi dell'Excel per ${result.summary.prices_assets} asset${result.summary.prices_series ? `, di cui ${result.summary.prices_series} senza serie, che ora l'hanno` : ""}.` : ""}
          {result.summary.prices_failed ? ` ${result.summary.prices_failed} asset senza prezzi salvati: manca il cambio del dollaro di quei giorni.` : ""}
          {result.summary.prices_skipped ? " I prezzi dell'Excel non sono stati salvati: li salva solo l'amministratore." : ""}</p>
        <div className="empty-actions">
          <Link className="button button-primary" to="/crypto/operations">Vai al registro</Link>
          <Link className="button" to="/crypto/checks#letto-atteso">Confronta con i saldi letti</Link>
          <button type="button" className="button button-quiet" onClick={() => setResult(null)}>Importa un altro file</button>
        </div>
      </Card> : null}

      {draft && preview ? <DraftView preview={preview} draft={draft} options={options} busy={busy}
        onChoose={choose}
        onAddAsset={(key, coingeckoId) => void act(`asset:${key}`, () => addCryptoImportAsset(preview.batch.id, key, coingeckoId))}
        onAddAll={() => void addAll(draft)}
        onChangeFile={() => fileInput.current?.click()}
        onLater={() => navigate("/crypto/operations")}
        onCommit={() => void commit()} /> : null}
      {draft ? <input ref={fileInput} type="file" accept=".json,application/json" hidden onChange={(event) => {
        const file = event.target.files?.[0];
        event.target.value = "";
        if (file && preview) void act("upload", async () => {
          await discardCryptoImport(preview.batch.id);
          const next = await uploadCryptoImport(file.name, await file.text());
          await refreshBatches();
          return next;
        });
      }} /> : null}
    </section>

    {history ? <SidePanel title="Importazioni precedenti" onClose={() => setHistory(false)}>
      {previous.length ? <ul className="batch-list">{previous.map((batch) => <li key={batch.id}>
        <div><b>{batch.filename ?? "registro"}</b><span className="sub">{batch.status === "undone"
          ? `annullata il ${formatDateTime(batch.undone_at)}` : `registrata il ${formatDateTime(batch.committed_at)}`}</span></div>
        <span className="figure">{batch.status === "committed" ? `${batch.operations ?? 0} operazioni` : NOT_APPLICABLE}</span>
        {batch.status === "committed" ? (batch.undo_blocker
          ? <span className="small muted">{batch.undo_blocker}</span>
          : canDelete ? <button type="button" className="button button-quiet danger-text" disabled={busy !== null} onClick={() => void undo(batch)}>Annulla</button> : null)
          : <Pill tone="neutral">annullata</Pill>}
      </li>)}</ul> : <p className="muted">Nessuna importazione registrata finora.</p>}
      <p className="panel-note">Un'importazione si annulla in blocco finché nessuna delle sue operazioni è stata modificata o tolta: dopo, si correggono le singole operazioni.</p>
    </SidePanel> : null}
  </main>;
}

function DraftView({ preview, draft, options, busy, onChoose, onAddAsset, onAddAll, onChangeFile, onLater, onCommit }: {
  preview: ImportPreview;
  draft: ImportDraft;
  options: OperationOptions | null;
  busy: string | null;
  onChoose: (choices: ImportChoices) => void;
  onAddAsset: (key: string, coingeckoId?: string | null) => void;
  onAddAll: () => void;
  onChangeFile: () => void;
  onLater: () => void;
  onCommit: () => void;
}) {
  const again = draft.counts.same + draft.counts.changed + draft.counts.kept > 0;
  const [view, setView] = useState<"years" | "rows">("years");
  const [rowFilter, setRowFilter] = useState<string>(again ? (draft.counts.changed ? "changed" : "new") : "all");
  const [coingecko, setCoingecko] = useState<Record<string, string>>({});
  const [values, setValues] = useState<Record<string, string>>({});
  const source = draft.file.source as { file?: string; sha256?: string } | null;
  const pendingAssets = draft.assets.filter((asset) => asset.action === "add");
  const venuesToCreate = draft.venues.filter((venue) => venue.action === "create").length;
  const similar = draft.venues.filter((venue) => venue.similar && !venue.chosen).length;
  const assetsToCreate = draft.assets.filter((asset) => asset.action === "manual" || asset.action === "fiat").length;
  const warned = draft.valuation.unpriced.length;
  const rows = useMemo(() => draft.rows.filter((row) =>
    rowFilter === "all" ? true
      : rowFilter === "warn" ? row.status === "error" || row.value_state === "unpriced"
      : row.status === rowFilter), [draft.rows, rowFilter]);
  const years = Object.entries(draft.years);
  const totals = YEAR_COLUMNS.map(([key]) => years.reduce((sum, [, counts]) => sum + (counts[key] ?? 0), 0));
  const sortedAssets = useMemo(() => [...(options?.assets ?? [])].sort((a, b) => a.symbol.localeCompare(b.symbol)), [options]);

  return <>
    <Card className="file-card">
      <span className="file-ico"><Icon name="file" size={20} /></span>
      <span><b>{draft.file.filename ?? "registro.json"}</b> · formato <span className="mono">{draft.file.format}</span></span>
      <button type="button" className="button" disabled={busy !== null} onClick={onChangeFile}>Cambia file</button>
      <span className="sub">{draft.file.generator ? <>Scritto da <span className="mono">{draft.file.generator}</span></> : null}
        {source?.file ? <> · dal file <span className="mono">{source.file}</span></> : null}
        {source?.sha256 ? <> (sha256 <span className="mono">{source.sha256.slice(0, 4)}…{source.sha256.slice(-4)}</span>)</> : null}</span>
    </Card>

    <MeasureStrip items={again ? [
      { label: "Nel file", value: draft.file.operations, detail: "operazioni" },
      { label: "Nuove", value: <span className="status-new">{draft.counts.new}</span>, detail: "si aggiungono" },
      { label: "Cambiate", value: <span className="status-warn">{draft.counts.changed}</span>, detail: "per ognuna scegli quale tenere" },
      { label: "Già presenti", value: draft.counts.same + draft.counts.kept, detail: `uguali: non si toccano${draft.counts.manual_in_app ? ` · ${draft.counts.manual_in_app} dell'app restano` : ""}` },
    ] : [
      { label: "Nel file", value: draft.file.operations, detail: draft.file.first_at ? `operazioni dal ${dayAndTime(draft.file.first_at).day}` : "operazioni" },
      { label: "Nuove", value: <span className="status-new">{draft.counts.new}</span>, detail: draft.first_import ? "il registro è vuoto" : "si aggiungono" },
      { label: "Venue e asset da creare", value: `${venuesToCreate} · ${assetsToCreate}`, detail: `${pendingAssets.length ? `${pendingAssets.length} da CoinGecko` : "nessuno da CoinGecko"}${similar ? ` · ${similar} nome da controllare` : ""}` },
      { label: "Con un avviso", value: <span className={warned || draft.counts.error ? "status-warn" : undefined}>{warned + draft.counts.error}</span>, detail: draft.counts.error ? `${draft.counts.error} righe con errore` : "proventi senza prezzo: entrano «da valutare»" },
    ]} />

    <div className="import-two">
      <Card title="Venue" aside={venuesToCreate ? <Pill tone="estimate">{venuesToCreate} da creare</Pill> : <Pill tone="measured">tutte abbinate</Pill>}>
        <div className="table-wrap"><table className="data-table compact-table">
          <thead><tr><th>Nel file</th><th className="num">Operazioni</th><th>Nell'app</th></tr></thead>
          <tbody>{draft.venues.map((venue) => <tr key={venue.name}>
            <td><b>{venue.name}</b>{venue.archived ? <span className="sub">archiviata</span> : null}</td>
            <td className="num">{venue.operations}</td>
            <td>{venue.action === "match" && !venue.similar && !venue.chosen
              ? <span className="status-ok">✓ {venue.app_name}</span>
              : <select className="inline" value={venue.action === "match" ? venue.venue_id ?? "" : ""} disabled={busy !== null}
                onChange={(event) => onChoose({ venues: { [venue.name]: event.target.value ? { action: "match", venue_id: event.target.value } : { action: "create" } } })}>
                <option value="">Crea venue manuale{venue.archived ? ", archiviata" : ""}</option>
                {(options?.venues ?? []).map((item) => <option key={item.id} value={item.id}>Abbina a {item.name}</option>)}
              </select>}
              {venue.similar && !venue.chosen ? <span className="sub">nome diverso: controlla l'abbinamento</span> : null}
              {venue.action === "create" && (venue.kind === "wallet" || venue.kind === "exchange") ? <span className="sub">nel file è un {venue.kind}: indirizzi e chiavi si collegano a mano</span> : null}</td>
          </tr>)}</tbody>
        </table></div>
      </Card>
      <Card title="Asset" aside={<>
        {pendingAssets.length ? <button type="button" className="button button-quiet" disabled={busy !== null} onClick={onAddAll}>Aggiungi i {pendingAssets.length} da CoinGecko</button> : null}
        {assetsToCreate ? <Pill tone="estimate">{assetsToCreate} da creare</Pill> : null}
      </>}>
        <div className="table-wrap import-assets"><table className="data-table compact-table">
          <thead><tr><th>Nel file</th><th className="num">Operazioni</th><th>Nell'app</th></tr></thead>
          <tbody>{draft.assets.map((asset) => <tr key={asset.key}>
            <td><span className="asset-cell">{asset.app ? <AssetBadge asset={asset.app} size={22} /> : <span className="asset-badge" style={{ width: 22, height: 22 }}>{asset.symbol.slice(0, 4)}</span>}
              <span><b>{asset.key}</b><span className="sub mono">{asset.coingecko_id ?? (asset.kind === "fiat" ? "valuta" : "senza id CoinGecko")}</span></span></span></td>
            <td className="num">{asset.operations}</td>
            <td>{asset.action === "match" ? <span className="status-ok">✓ {asset.app?.symbol} in anagrafica{asset.has_prices ? "" : " · senza prezzi"}</span>
              : asset.action === "fiat" ? <span className="status-new">si crea la valuta</span>
              : asset.action === "add" ? <span className="asset-actions">
                <button type="button" className="button" disabled={busy !== null} onClick={() => onAddAsset(asset.key)}>{busy === `asset:${asset.key}` ? "Aggiungo…" : "Aggiungi da CoinGecko"}</button>
                <button type="button" className="link-action" disabled={busy !== null} onClick={() => onChoose({ assets: { [asset.key]: { action: "manual" } } })}>tienilo manuale</button>
              </span>
              : <span className="asset-actions">
                <span>asset manuale, senza prezzo</span>
                {coingecko[asset.key] === undefined
                  ? <button type="button" className="link-action" onClick={() => setCoingecko((current) => ({ ...current, [asset.key]: asset.coingecko_id ?? "" }))}>completa con l'id CoinGecko</button>
                  : <>
                    <input className="inline mono" placeholder="id CoinGecko" aria-label={`Id CoinGecko di ${asset.key}`} value={coingecko[asset.key]} onChange={(event) => setCoingecko((current) => ({ ...current, [asset.key]: event.target.value }))} />
                    <button type="button" className="button button-quiet" disabled={busy !== null || !coingecko[asset.key].trim()} onClick={() => onAddAsset(asset.key, coingecko[asset.key].trim())}>Aggiungi</button>
                  </>}
              </span>}
              {asset.action !== "add" && asset.action !== "fiat" ? <select className="inline import-match" aria-label={`Abbina ${asset.key}`} value={asset.action === "match" ? asset.asset_id ?? "" : ""} disabled={busy !== null}
                onChange={(event) => onChoose({ assets: { [asset.key]: event.target.value ? { action: "match", asset_id: event.target.value } : { action: "manual" } } })}>
                <option value="">{asset.coingecko_id && asset.action === "manual" ? "Asset manuale" : "Crea come asset manuale"}</option>
                {sortedAssets.map((item) => <option key={item.id} value={item.id}>Abbina a {item.symbol} · {item.name}</option>)}
              </select> : null}
            </td>
          </tr>)}</tbody>
        </table></div>
      </Card>
    </div>

    <Card title="Operazioni" aside={<SegmentedControl small ariaLabel="Vista" value={view} onChange={(value) => setView(value as "years" | "rows")}
      options={[{ value: "years", label: "Per anno e tipo" }, { value: "rows", label: "Riga per riga" }]} />}>
      {view === "years" ? <>
        {again ? <p className="muted small">Solo le differenze: nuove e cambiate. Il resto è uguale.</p> : null}
        {years.length ? <div className="table-wrap"><table className="data-table year-table">
          <thead><tr><th>Anno</th>{YEAR_COLUMNS.map(([, label]) => <th key={label} className="num">{label}</th>)}<th className="num">Totale</th></tr></thead>
          <tbody>{years.map(([year, counts]) => <tr key={year}><td><b>{year}</b></td>
            {YEAR_COLUMNS.map(([key]) => <td key={key} className="num">{counts[key] || NOT_APPLICABLE}</td>)}
            <td className="num"><b>{Object.values(counts).reduce((sum, count) => sum + count, 0)}</b></td></tr>)}</tbody>
          {years.length > 1 ? <tfoot><tr><td>Totale</td>{totals.map((total, index) => <td key={index} className="num">{total}</td>)}<td className="num">{totals.reduce((a, b) => a + b, 0)}</td></tr></tfoot> : null}
        </table></div> : <p className="muted">Niente di nuovo da registrare: il file è già tutto nel registro.</p>}
        {draft.closed_years?.length ? <div className="note-box warn"><Icon name="lock" size={15} /><span><b>Righe in anni chiusi:</b> {draft.closed_years.map((item) => `${item.year} (${item.rows})`).join(", ")}. I numeri dichiarati di quegli anni non cambiano; cambiano gli strati di oggi e il ricalcolo, che li mostra accanto.</span></div> : null}
        <p className="card-note">«Altro» sono uscite, vendite e aperture. Le date del file sono in UTC; l'ora originale, se c'è, resta nel riferimento.</p>
      </> : <>
        <div className="seg-row"><SegmentedControl small ariaLabel="Filtro" value={rowFilter} onChange={setRowFilter} options={again ? [
          { value: "changed", label: `Cambiate · ${draft.counts.changed}` },
          { value: "new", label: `Nuove · ${draft.counts.new}` },
          { value: "same", label: `Già presenti · ${draft.counts.same}` },
          ...(draft.counts.kept ? [{ value: "kept", label: `Tue versioni · ${draft.counts.kept}` }] : []),
          ...(draft.counts.error ? [{ value: "error", label: `Errori · ${draft.counts.error}` }] : []),
        ] : [
          { value: "all", label: `Tutte · ${draft.file.operations}` },
          { value: "warn", label: `Con avviso · ${warned + draft.counts.error}` },
        ]} /></div>
        <div className="table-wrap"><table className="data-table import-rows">
          <thead><tr><th>Stato</th><th>Data</th><th>Tipo</th><th>Movimento</th><th>Dove</th><th>Riferimento</th>{again ? <th>Quale tenere</th> : null}</tr></thead>
          <tbody>{rows.map((row) => <ImportRowView key={row.index} row={row} again={again} disabled={busy !== null}
            onDecide={(decision) => row.ref && onChoose({ changed: { [row.ref]: decision } })} />)}</tbody>
        </table></div>
        {draft.rows_total > draft.rows.length ? <p className="card-note">Mostrate le prime {draft.rows.length} righe su {draft.rows_total}: prima le nuove e le cambiate.</p> : null}
        <p className="card-note">«Cambiata»: stesso riferimento d'origine, contenuto diverso. Succede quando l'estratto è stato corretto o quando hai modificato l'operazione nell'app.</p>
      </>}
    </Card>

    <div className="import-two">
      <Card title="Proventi e pagamenti da valutare" aside={<>
        {draft.valuation.daily_close.count + draft.valuation.month_average.count ? <Pill tone="measured">{draft.valuation.daily_close.count + draft.valuation.month_average.count} valutati</Pill> : null}
        {warned ? <Pill tone="estimate">{warned} senza prezzo</Pill> : null}
      </>}>
        <div className="table-wrap"><table className="data-table compact-table">
          <thead><tr><th>Come</th><th className="num">Operazioni</th><th className="num">Valore</th></tr></thead>
          <tbody>
            <tr><td>Chiusura del giorno</td><td className="num">{draft.valuation.daily_close.count}</td><td className="num">{formatCurrency(draft.valuation.daily_close.value)}</td></tr>
            <tr><td>Media del mese<span className="sub">interessi sommati per mese</span></td><td className="num">{draft.valuation.month_average.count}</td><td className="num">{formatCurrency(draft.valuation.month_average.value)}</td></tr>
            {draft.valuation.manual.count ? <tr><td>Scritti a mano</td><td className="num">{draft.valuation.manual.count}</td><td className="num">{formatCurrency(draft.valuation.manual.value)}</td></tr> : null}
            {draft.valuation.pending ? <tr><td>In attesa dell'asset<span className="sub">si valutano dopo l'aggiunta da CoinGecko</span></td><td className="num">{draft.valuation.pending}</td><td className="num">{NOT_APPLICABLE}</td></tr> : null}
          </tbody>
        </table></div>
        {warned ? <>
          <div className="sect-title">Senza prezzo <span className="muted">lasciati vuoti entrano «da valutare» e compaiono fra le operazioni da controllare</span></div>
          <div className="table-wrap unpriced"><table className="data-table compact-table">
            <thead><tr><th>Data</th><th>Provento</th><th className="num">Valore €</th></tr></thead>
            <tbody>{draft.valuation.unpriced.slice(0, 60).map((row) => {
              const key = row.ref ?? String(row.index);
              const leg = row.legs.find((item) => item.role === "in") ?? row.legs.find((item) => item.role === "out");
              return <tr key={key}><td className="figure">{dayAndTime(row.at).day}</td>
                <td>{leg ? signedQuantity(leg.quantity, leg.asset) : NOT_APPLICABLE}<span className="sub">{sourceLabel(row.source ?? "manual")}{row.source_ref ? ` · ${row.source_ref}` : ""}</span></td>
                <td className="num"><input className="inline mono" inputMode="decimal" placeholder="valore €" value={values[key] ?? ""}
                  onChange={(event) => setValues((current) => ({ ...current, [key]: event.target.value }))}
                  onBlur={() => values[key] !== undefined && onChoose({ values: { [key]: values[key].trim() || null } })} /></td></tr>;
            })}</tbody>
          </table></div>
          {draft.valuation.unpriced.length > 60 ? <p className="card-note">Mostrati i primi 60 su {draft.valuation.unpriced.length}: gli altri si valutano dopo, dal registro.</p> : null}
        </> : <p className="card-note">Proventi e pagamenti in cripto senza controvalore li valuta l'app con le sue serie, come dice il file.</p>}
      </Card>
      <Card title="Strati di apertura e anni dichiarati" aside={<Pill tone="neutral">si usano dal giro C7 e C8</Pill>}>
        {draft.tax.start || draft.tax.years.length ? <>
          <dl className="op-kv">
            <div><dt>Inizio del calcolo</dt><dd className="figure">{draft.tax.start_local ? draft.tax.start_local.replace("T", " ").slice(0, 16).split(" ").map((part, index) => index ? part : part.split("-").reverse().join("/")).join(" ") : NOT_APPLICABLE}</dd>
              <dd className="small muted">{draft.tax.start ? `ora italiana · ${dayAndTime(draft.tax.start, "UTC").day} ${dayAndTime(draft.tax.start, "UTC").time} UTC` : ""}</dd></div>
            <div><dt>Strati di apertura</dt><dd className="figure">{draft.tax.lots}</dd><dd className="small muted">{draft.tax.lot_assets} asset{draft.tax.replaces_lots ? " · sostituiscono quelli di adesso" : ""}</dd></div>
            <div><dt>Anni dichiarati</dt><dd className="figure">{draft.tax.years.length ? draft.tax.years.join(" · ") : NOT_APPLICABLE}</dd><dd className="small muted">numeri congelati{draft.tax.replaces_years.length ? ` · sostituiscono ${draft.tax.replaces_years.join(", ")}` : ""}</dd></div>
          </dl>
          {draft.tax.check ? <p className={`note-box${draft.tax.check.differing.length ? " warn" : ""}`}><Icon name="check" size={16} /><span>
            <b>Controllo:</b> le quantità degli strati tornano con i saldi del registro all'inizio del calcolo per {draft.tax.check.matching} asset su {draft.tax.check.assets}.
            {draft.tax.check.differing.length ? ` Non tornano: ${draft.tax.check.differing.map((item) => `${item.asset} (strati ${item.lots}, registro ${item.registry})`).join(", ")}.` : ""}
            {draft.tax.check.uncovered.length ? ` Hanno un saldo senza strato: ${draft.tax.check.uncovered.join(", ")}; alla cessione la parte scoperta avrà costo zero.` : ""}
          </span></p> : null}
        </> : <p className="muted">Il file non porta strati di apertura né anni dichiarati: quelli dell'app restano come sono.</p>}
      </Card>
    </div>

    {draft.prices ? <PricesCard prices={draft.prices} /> : null}

    <div className="commit-bar">
      <span className="grow">{draft.blockers.length
        ? <span className="status-warn">{draft.blockers.join(" ")}</span>
        : again
          ? <><b>Si aggiungono {draft.counts.new} operazioni</b>{draft.updates ? ` e se ne aggiornano ${draft.updates} come hai scelto` : ""}. Le altre {draft.counts.same + draft.counts.kept + (draft.counts.changed - draft.updates)} non si toccano.{draft.prices ? ` Si salvano i prezzi dell'Excel di ${draft.prices.assets.length} asset.` : ""}</>
          : <><b>Si registrano {draft.writes} operazioni</b>, si creano {venuesToCreate} venue e {assetsToCreate} asset{draft.tax.lots ? `, si conservano ${draft.tax.lots} strati di apertura` : ""}{draft.tax.years.length ? ` e ${draft.tax.years.length} anni dichiarati` : ""}. Finché non modifichi le operazioni importate, l'importazione si annulla in blocco da «Importazioni precedenti».</>}</span>
      <button type="button" className="button button-quiet" onClick={onLater}>Salva e continua dopo</button>
      <button type="button" className="button button-primary" disabled={!draft.ready || busy !== null || (!draft.writes && !draft.counts.changed && !draft.prices)} onClick={onCommit}>
        {busy === "commit" ? "Registrazione…" : again ? (draft.writes || draft.counts.changed ? "Registra le differenze" : "Salva i prezzi") : `Registra ${draft.writes} operazioni`}
      </button>
    </div>
    <p className="muted small import-batch-ref">Bozza {preview.batch.id.slice(0, 8)} · caricata il {formatDateTime(preview.batch.created_at)}</p>
  </>;
}

const PRICE_EFFECTS: Record<PriceEffect, [number, string]> = {
  series: [0, "diventano la serie in uso"],
  before: [1, "valgono prima della serie in uso"],
  pending: [2, "si decide dopo l'aggiunta da CoinGecko"],
  covered: [3, "solo archivio: la serie in uso copre già quei giorni"],
  unused: [4, "solo archivio: la serie in uso è Yahoo"],
  fiat: [5, "non servono: è una valuta"],
};

function PricesCard({ prices }: { prices: ImportPrices }) {
  const { isAdmin } = useAuth();
  const rows = [...prices.assets].sort((a, b) => PRICE_EFFECTS[a.effect][0] - PRICE_EFFECTS[b.effect][0] || a.asset.localeCompare(b.asset));
  const useful = (prices.effects.series ?? 0) + (prices.effects.before ?? 0);
  return <Card title="Prezzi dell'Excel" aside={<>
    <Pill tone="neutral">{prices.assets.length} asset · {prices.points.toLocaleString("it-IT")} prezzi</Pill>
    {useful ? <Pill tone="measured">{useful} riempiono un buco</Pill> : null}
  </>}>
    {!isAdmin ? <p className="note-box warn"><Icon name="lock" size={16} /><span>I prezzi vanno nella cache condivisa: li salva solo l&apos;amministratore. Con il tuo utente l&apos;importazione li salta.</span></p> : null}
    <div className="table-wrap unpriced"><table className="data-table compact-table">
      <thead><tr><th>Asset</th><th className="num">Prezzi</th><th>Periodo</th><th>Effetto</th></tr></thead>
      <tbody>{rows.map((row) => <tr key={row.asset}>
        <td>{row.asset}</td>
        <td className="num">{row.points}</td>
        <td className="figure">{row.first_date ? `${formatDate(row.first_date)} – ${formatDate(row.last_date)}` : NOT_APPLICABLE}</td>
        <td className={row.effect === "series" || row.effect === "before" ? "" : "muted"}>{PRICE_EFFECTS[row.effect][1]}{row.effect === "before" && row.until ? `, dal ${formatDate(row.until)}` : ""}</td>
      </tr>)}</tbody>
    </table></div>
    <p className="card-note">Prezzi giornalieri in euro, salvati in dollari con il cambio del giorno. Riempiono solo i buchi: per un asset senza serie diventano la serie in uso; per uno con la sola serie CoinGecko valgono prima del suo inizio, per il valore di un giorno e mai per un rendimento. Gli altri restano come archivio. Annullare l&apos;importazione non li toglie.</p>
  </Card>;
}

function ImportRowView({ row, again, disabled, onDecide }: { row: ImportRow; again: boolean; disabled: boolean; onDecide: (decision: "file" | "app") => void }) {
  const [tone, label] = STATUS[row.status];
  const outs = row.legs.filter((leg) => leg.role === "out");
  const ins = row.legs.filter((leg) => leg.role === "in");
  const venues = [...new Set(row.legs.map((leg) => leg.venue))].join(" → ");
  const networks = [...new Set(row.legs.map((leg) => leg.network).filter(Boolean))].join(", ");
  const kind = row.kind as OperationKind;
  const movement = [
    outs.length > 2 ? `${outs.length} asset` : outs.map((leg) => signedQuantity(leg.quantity, leg.asset)).join(" "),
    ins.length > 2 ? `${ins.length} asset` : ins.map((leg) => signedQuantity(leg.quantity, leg.asset)).join(" "),
  ].filter(Boolean).join(" → ") || row.legs.map((leg) => signedQuantity(leg.quantity, leg.asset)).join(" ");
  return <>
    <tr>
      <td className={tone}>{label}{row.value_state === "unpriced" ? <span className="sub status-warn">da valutare</span> : null}</td>
      <td className="figure">{row.at ? dayAndTime(row.at).day : NOT_APPLICABLE}</td>
      <td>{KIND_INFO[kind] ? <span className="op-type"><i style={{ background: KIND_INFO[kind].color }} />{KIND_INFO[kind].label}</span> : row.kind}</td>
      <td className="mono">{movement}</td>
      <td>{venues}{networks ? <span className="sub">{networks}</span> : null}</td>
      <td className="ref">{row.source ? sourceLabel(row.source) : ""}{row.source_ref ? <><br />{row.source_ref}</> : null}</td>
      {again ? <td>{row.status === "changed" ? <SegmentedControl small ariaLabel="Quale tenere" value={row.decision ?? "file"} onChange={(value) => !disabled && onDecide(value as "file" | "app")}
        options={[{ value: "file", label: "Il file" }, { value: "app", label: "L'app" }]} /> : null}</td> : null}
    </tr>
    {row.status === "error" ? <tr className="import-detail"><td colSpan={again ? 7 : 6}><span className="status-error">{row.error}</span></td></tr> : null}
    {row.status === "changed" && row.changes.length ? <tr className="import-detail"><td colSpan={7}>
      {row.changes.map((change) => <div key={change.field} className="change-line"><b>{change.field}</b>
        <span className="diff-old">{formatChange(change.app)}</span><span className="diff-new">{formatChange(change.file)}</span></div>)}
    </td></tr> : null}
  </>;
}

function formatChange(value: unknown): string {
  if (value == null || value === "") return "—";
  if (Array.isArray(value)) return value.length ? value.join(" · ") : "—";
  if (typeof value === "boolean") return value ? "sì" : "no";
  return String(value);
}
