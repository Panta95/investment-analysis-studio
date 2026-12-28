import { useCallback, useEffect, useRef, useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";

import { getAccount, listAccounts } from "../../api/accounts";
import {
  aggregateImport, aggregateImportOrders, clearImports, commitImport, deleteImport, deleteImportDocument, deleteImportRow, getImport,
  getImportSettings, listImports, resolveImportRow, setImportSettings, uploadImport,
  type ImportBatch, type ImportDecision, type ImportOrderGroup, type ImportPreview, type ImportRow,
} from "../../api/brokerImports";
import { getPortfolio } from "../../api/portfolios";
import { useConfirm } from "../../components/ConfirmDialog";
import { useHistoryDraft, useHistoryRefresh } from "../../history/HistoryProvider";
import { errorMessage, formatCurrency, formatDate } from "../../lib/format";
import { newUuid } from "../../lib/uuid";
import type { TransactionCreatePayload } from "../../types/wealth";
import type { ViewedDocument } from "./DocumentViewer";
import { actionable, cashByCurrency, type FilterKey } from "./model";

/** Un file già caricato in un'altra importazione: si riapre quella o lo si aggiunge come tranche. */
interface PreviousDocument { name: string; batch: string; file: File; uploadId: string; destination?: string }
interface UploadReference { name: string; reference: string }
/** Il conto del portafoglio, con il saldo di ogni sezione: { EUR: …, USD: … }. */
interface ImportAccount { id: string; name: string; balances: Record<string, number> }
/** Il caricamento in corso: un file alla volta, poi l'aggiornamento dell'anteprima (`current` null). */
export interface UploadProgress { total: number; done: number; current: string | null; read: number; duplicates: number; failed: number }

const LEFTOVERS = " Alcuni allegati sono rimasti sul disco; il problema è stato registrato in Diagnostica.";

/**
 * Lo stato della pagina d'importazione: la bozza aperta (`?batch=`), le
 * importazioni precedenti, la selezione, la riga aperta e le azioni. Le
 * azioni passano tutte da `run`, che ne lascia partire una alla volta.
 */
export function useBrokerImport() {
  const { portfolioId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const batchId = params.get("batch") || "";
  const confirm = useConfirm();
  const [name, setName] = useState("");
  const [account, setAccount] = useState<ImportAccount | null>(null);
  const [batches, setBatches] = useState<ImportBatch[]>([]);
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [filter, setFilter] = useState<FilterKey>("work");
  /** La riga con il dettaglio aperto: una alla volta. */
  const [openRow, setOpenRow] = useState<string | null>(null);
  const [dirty, setDirty] = useState(false);
  const [stale, setStale] = useState(false);
  const [uploadReferences, setUploadReferences] = useState<UploadReference[]>([]);
  const [uploadProgress, setUploadProgress] = useState<UploadProgress | null>(null);
  /** Il PDF aperto nel pannello accanto alle righe. */
  const [viewer, setViewer] = useState<ViewedDocument | null>(null);
  /** Il portafoglio ignora i giri interni fra depositi (null finché non si sa). */
  const [ignoreTransfers, setIgnoreTransfers] = useState<boolean | null>(null);
  const [previousDocuments, setPreviousDocuments] = useState<PreviousDocument[]>([]);
  const generation = useRef(0);
  const lock = useRef(false);

  const reload = useCallback(async () => {
    const owner = ++generation.current;
    try {
      const [portfolio, list, data, settings] = await Promise.all([
        getPortfolio(portfolioId),
        listImports(portfolioId),
        batchId ? getImport(batchId) : Promise.resolve(null),
        getImportSettings(portfolioId),
      ]);
      const [linked, accounts] = portfolio.account_id
        ? await Promise.all([getAccount(portfolio.account_id), listAccounts()])
        : [null, null];
      if (owner !== generation.current) return;
      if (data && data.portfolio_id !== portfolioId) throw new Error("La bozza appartiene a un altro portafoglio.");
      setName(portfolio.name);
      setAccount(linked ? {
        id: linked.id, name: linked.name,
        balances: Object.fromEntries([linked, ...(accounts?.results ?? []).filter((item) => item.parent_account_id === linked.id)]
          .map((item) => [item.currency, item.balance])),
      } : null);
      setBatches(list); setPreview(data); setStale(false); setIgnoreTransfers(settings.ignore_internal_transfers);
      setSelected((previous) => new Set([...previous].filter((id) => data?.rows.some((row) => row.id === id && actionable(row)))));
    } finally { if (owner === generation.current) setLoading(false); }
  }, [portfolioId, batchId]);

  useEffect(() => {
    setLoading(true); setBatches([]); setPreview(null); setOpenRow(null); setDirty(false); setSelected(new Set()); setViewer(null);
    void reload().catch((e) => setError(errorMessage(e)));
    return () => { generation.current++; };
  }, [reload]);
  useHistoryDraft(`import:${batchId}`, dirty, async () => { setOpenRow(null); setDirty(false); await reload(); });
  useHistoryRefresh(() => { if (dirty) setStale(true); else void reload().catch((e) => setError(errorMessage(e))); });

  /** Torna alla pagina vuota (nessuna bozza aperta), dopo un'eliminazione. */
  function leaveBatch() {
    generation.current++;
    setPreview(null); setOpenRow(null); setDirty(false); setSelected(new Set());
    setFilter("work"); setStale(false); setPreviousDocuments([]); setUploadReferences([]); setParams({});
  }

  async function run(action: () => Promise<void>) {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError("");
    try { await action(); } catch (e) { setError(errorMessage(e)); }
    finally { lock.current = false; setBusy(false); }
  }

  async function changeBatch(next: string) {
    if (dirty && !await confirm({ title: "Modifiche non salvate", message: "Vuoi scartare le modifiche e cambiare importazione?", confirmLabel: "Scarta modifiche" })) return false;
    if (next !== batchId) { generation.current++; setLoading(true); }
    setPreview(null); setOpenRow(null); setDirty(false); setSelected(new Set());
    setFilter("work"); setError(""); setMessage(""); setPreviousDocuments([]); setUploadReferences([]); setStale(false);
    setParams(next ? { batch: next } : {});
    return true;
  }

  async function upload(files: FileList | File[] | null) {
    if (!files?.length || loading) return;
    const picked = [...files];
    await run(async () => {
      let destination = batchId || undefined;
      const notices: string[] = [];
      const references: UploadReference[] = [];
      const previous: PreviousDocument[] = [];
      const progress: UploadProgress = { total: picked.length, done: 0, current: null, read: 0, duplicates: 0, failed: 0 };
      try {
        for (const file of picked) {
          setUploadProgress({ ...progress, current: file.name });
          try {
            const result = await uploadImport(portfolioId, file, destination);
            if (result.diagnostic_reference) references.push({ name: file.name, reference: result.diagnostic_reference });
            if (result.already_loaded) {
              progress.duplicates++;
              notices.push(`${file.name}: già presente nelle importazioni.`);
              previous.push({ name: file.name, batch: result.batch_id, file, uploadId: newUuid(), destination });
            } else { progress.read++; destination ??= result.batch_id; }
          } catch (e) { progress.failed++; notices.push(`${file.name}: ${errorMessage(e)}`); }
          progress.done++;
        }
        setUploadProgress({ ...progress, current: null });
        setPreviousDocuments(previous.map((item) => ({ ...item, destination: item.destination ?? destination })));
        setUploadReferences(references);
        setMessage(notices.join(" ") || "Documenti letti. Controlla le righe prima di registrarle.");
        if (destination && destination !== batchId) setParams({ batch: destination });
        else await reload();
      } finally { setUploadProgress(null); }
    });
  }

  async function toggleIgnoreTransfers() {
    if (ignoreTransfers == null) return;
    await run(async () => {
      const next = !ignoreTransfers;
      await setImportSettings(portfolioId, { ignore_internal_transfers: next });
      setMessage(next ? "I giri interni fra depositi ora sono ignorati in questo portafoglio." : "I giri interni fra depositi tornano fra le righe escluse.");
      if (filter === "ignored" && !next) setFilter("work");
      await reload();
    });
  }

  async function addAsPart(item: PreviousDocument) {
    await run(async () => {
      const result = await uploadImport(portfolioId, item.file, item.destination, true, item.uploadId);
      setPreviousDocuments((old) => old.filter((d) => d !== item).map((d) => ({ ...d, destination: d.destination ?? result.batch_id })));
      setMessage(`${item.name}: aggiunto come nuova tranche. Sommalo con "Aggrega in un'operazione" nella riga dell'ordine.`);
      if (result.batch_id !== batchId) setParams({ batch: result.batch_id });
      else await reload();
    });
  }

  async function aggregate(group: ImportOrderGroup) {
    if (!preview || dirty || stale) return;
    const rows = preview.rows.filter((row) => group.row_ids.includes(row.id));
    await run(async () => {
      const result = await aggregateImport(preview, rows);
      // La riga che nasce si apre e si seleziona: pronta da registrare (reload toglie la scelta se non lo è).
      setOpenRow(result.row_id);
      setSelected((old) => new Set([...old].filter((id) => !group.row_ids.includes(id)).concat(result.row_id)));
      setMessage(`${result.summary.parts} contabili sommate in una sola operazione. Controlla i totali prima di registrarla.`);
      await reload();
    });
  }

  /** Gli ordini che si possono sommare adesso: quelli con la somma già calcolata. */
  const summable = preview?.orders.filter((group) => group.summary) ?? [];

  async function aggregateAll() {
    if (!preview || dirty || stale || !summable.length) return;
    const count = summable.length === 1 ? "l'ordine" : `i ${summable.length} ordini`;
    if (!await confirm({
      title: "Aggrega gli ordini",
      message: `Ogni ordine diventa una sola operazione con la quantità totale e il prezzo medio ponderato: si aggregano ${count} con la somma calcolata, ognuno con le sue contabili. Le righe restano in bozza, da controllare e registrare.`,
      confirmLabel: summable.length === 1 ? "Aggrega l'ordine" : `Aggrega ${summable.length} ordini`,
    })) return;
    await run(async () => {
      const result = await aggregateImportOrders(preview);
      setOpenRow(null);
      setSelected((old) => {
        const merged = new Set(summable.flatMap((group) => group.row_ids));
        return new Set([...old].filter((id) => !merged.has(id)).concat(result.aggregated.map((item) => item.row_id)));
      });
      const done = result.aggregated.length === 1 ? "1 ordine aggregato" : `${result.aggregated.length} ordini aggregati`;
      const skipped = result.skipped.length
        ? ` Non aggregati: ${result.skipped.map((item) => `ordine ${item.broker_order}${item.reason ? ` (${item.reason})` : ""}`).join("; ")}.`
        : "";
      setMessage(`${done}: ogni ordine è ora una sola operazione. Controlla i totali prima di registrare.${skipped}`);
      await reload();
    });
  }

  const chosen = preview?.rows.filter((row) => selected.has(row.id) && actionable(row)) ?? [];
  const inserts = chosen.filter((row) => !row.target_id || row.target_id === "new").length;
  const cash = cashByCurrency(chosen);

  async function commit() {
    if (!preview || !chosen.length || dirty) return;
    if (!await confirm({ title: "Conferma importazione", message: `${inserts} inserimenti e ${chosen.length - inserts} aggiornamenti in ${preview.portfolio_name}. Variazione liquidità: ${cash.map((item) => formatCurrency(item.value, item.currency)).join(" · ")}. Le altre righe rimarranno in bozza.`, confirmLabel: "Registra operazioni" })) return;
    await run(async () => {
      const result = await commitImport(preview, chosen);
      setMessage(`Registrate: ${result.inserted} nuove operazioni, ${result.updated} aggiornamenti. Puoi annullare il blocco dalla cronologia.`);
      setSelected(new Set()); setOpenRow(null); await reload();
    });
  }

  async function removeDocument(id?: string) {
    if (!await confirm({ title: id ? "Elimina allegato" : "Svuota i miei documenti", message: id ? "Il file originale sarà eliminato. Operazioni e dati già estratti rimarranno disponibili." : "Saranno eliminati tutti i tuoi Excel e PDF caricati, anche negli altri portafogli. Operazioni, bozze e provenienza rimarranno disponibili.", confirmLabel: "Elimina file", danger: true })) return;
    await run(async () => { await deleteImportDocument(id); await reload(); });
  }

  async function clearWorkspace() {
    if (!await confirm({ title: "Svuota tutte le importazioni", message: `Saranno eliminate tutte le tue importazioni di ${name}: bozze, dati estratti e allegati. Le transazioni già registrate, i movimenti di conto e i saldi saranno conservati. La cronologia delle operazioni resterà utilizzabile, ma lo svuotamento delle importazioni non è annullabile.${dirty ? " Anche le modifiche non salvate alla bozza saranno scartate." : ""}`, confirmLabel: "Svuota importazioni", danger: true })) return;
    await run(async () => {
      const result = await clearImports(portfolioId);
      leaveBatch(); setBatches([]);
      setMessage(`Eliminate ${result.deleted_batches} importazioni. Le transazioni registrate sono state conservate.${result.remaining_files ? LEFTOVERS : ""}`);
    });
  }

  async function removeDraft() {
    if (!preview) return;
    const id = preview.id;
    if (!await confirm({ title: "Elimina bozza", message: `Sarà eliminata solo l’importazione aperta di ${name}, con i suoi dati estratti e allegati (${preview.documents.map((doc) => doc.filename).join(", ")}). Le transazioni già registrate, i saldi e la cronologia saranno conservati. I dati già utilizzati nelle altre bozze resteranno disponibili. L’eliminazione non è annullabile.${dirty ? " Anche le modifiche non salvate saranno scartate." : ""}`, confirmLabel: "Elimina bozza", danger: true })) return;
    await run(async () => {
      const result = await deleteImport(id);
      leaveBatch(); setBatches((current) => current.filter((batch) => batch.id !== id));
      setMessage(`Bozza eliminata. Le transazioni registrate sono state conservate.${result.remaining_files ? LEFTOVERS : ""}`);
    });
  }

  async function removeRow(row: ImportRow) {
    const files = [...new Set(row.origins.map((origin) => origin.filename))];
    if (!await confirm({ title: "Elimina dalla bozza", message: `Sarà eliminata dalla bozza l’operazione ${row.source.name || "da verificare"}${row.payload.trade_date ? ` del ${formatDate(row.payload.trade_date)}` : ""}, con i dati estratti e le fonti unite. Saranno eliminati anche i documenti originali usati solo da questa operazione (${files.join(", ")}); un file che contiene altre operazioni, come un Excel, resta disponibile. Le transazioni registrate, i saldi e la cronologia non cambiano. L’eliminazione non è annullabile.`, confirmLabel: "Elimina dalla bozza", danger: true })) return;
    await run(async () => {
      const result = await deleteImportRow(row);
      const removed = result.deleted_documents.length ? ` Documenti eliminati: ${result.deleted_documents.join(", ")}.` : " Nessun documento eliminato: i file sono usati da altre operazioni.";
      const leftovers = result.remaining_files ? LEFTOVERS : "";
      setSelected((old) => { const next = new Set(old); next.delete(row.id); return next; });
      setDirty(false);
      if (result.batch_deleted) {
        leaveBatch(); setBatches((current) => current.filter((batch) => batch.id !== result.batch_id));
        setMessage(`Operazione eliminata: la bozza non conteneva altro ed è stata chiusa.${removed}${leftovers}`);
      } else {
        setOpenRow(null);
        setMessage(`Operazione eliminata dalla bozza.${removed}${leftovers}`);
        await reload();
      }
    });
  }

  /** Apre o chiude il dettaglio di una riga; con correzioni in corso chiede prima. */
  async function toggleRow(id: string) {
    if (dirty && !await confirm({ title: "Modifiche non salvate", message: "Vuoi scartare le modifiche ai campi di questa riga?", confirmLabel: "Scarta modifiche" })) return;
    setDirty(false); setOpenRow((current) => current === id ? null : id);
  }

  async function chooseFilter(next: FilterKey) {
    if (dirty && !await confirm({ title: "Modifiche non salvate", message: "Vuoi scartare le modifiche ai campi di questa riga?", confirmLabel: "Scarta modifiche" })) return;
    setDirty(false); setOpenRow(null); setFilter(next);
  }

  function resolve(row: ImportRow, decision: ImportDecision, fields: Partial<TransactionCreatePayload>, target?: string | null) {
    if (!preview) return Promise.resolve();
    return run(async () => {
      const result = await resolveImportRow(preview, row, decision, fields, target);
      setMessage(result.message); setDirty(false); setOpenRow(null); await reload();
    });
  }

  return {
    portfolioId, batchId, name, account, batches, preview, error, message, busy, loading, stale, dirty,
    selected, setSelected, filter, chooseFilter, openRow, toggleRow, setDirty,
    uploadReferences, uploadProgress, previousDocuments, chosen, viewer, showDocument: setViewer, inserts, cash,
    ignoreTransfers, toggleIgnoreTransfers,
    reload: () => run(reload), changeBatch, upload, addAsPart, aggregate, aggregateAll, summable, commit, removeDocument, clearWorkspace,
    removeDraft, removeRow, resolve,
  };
}

export type BrokerImportState = ReturnType<typeof useBrokerImport>;
