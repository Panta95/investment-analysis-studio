import { useCallback, useEffect, useRef, useState } from "react";

import { deleteFactorSeries, getFactorDataOverview, listFactorSeries, refreshFactorSource } from "../api/factors";
import { refreshFxRates } from "../api/prices";
import { useAuth } from "../auth/AuthContext";
import { useConfirm } from "../components/ConfirmDialog";
import Icon from "../components/ui/Icon";
import { PageHead } from "../components/ui/Layout";
import { SplitButton } from "../components/ui/Menu";
import { GuideHelp } from "../guide/GuideHelp";
import { errorMessage, plural } from "../lib/format";
import type { FactorDataOverview, FactorSeries } from "../types/factors";
import ImportPanel from "./factor-data/ImportPanel";
import { SOURCES, type PublicSource, type SeriesFilter } from "./factor-data/model";
import SeriesCard from "./factor-data/SeriesCard";
import SourcesCard from "./factor-data/SourcesCard";
import "../styles/factor-data.css";

/**
 * Analisi › Dati e fonti: le serie che leggono l'analisi fattoriale e le
 * regressioni. Le fonti pubbliche si aggiornano solo a richiesta; le serie
 * salvate stanno in una tabella con il dettaglio nella riga; un CSV si importa
 * nel pannello laterale, con l'anteprima delle unità.
 */
export default function FactorDataPage() {
  const { isAdmin } = useAuth();
  const confirm = useConfirm();
  const [series, setSeries] = useState<FactorSeries[]>([]);
  const [overview, setOverview] = useState<FactorDataOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [filter, setFilter] = useState<SeriesFilter>("all");
  const [open, setOpen] = useState<string | null>(null);
  const [importing, setImporting] = useState<{ existing: FactorSeries | null } | null>(null);
  const ticket = useRef(0);

  const load = useCallback(async () => {
    const current = ++ticket.current;
    try {
      const [list, usage] = await Promise.all([listFactorSeries(), getFactorDataOverview()]);
      if (current !== ticket.current) return;
      setSeries(list);
      setOverview(usage);
    } catch (cause) {
      if (current === ticket.current) setError(errorMessage(cause));
    } finally {
      if (current === ticket.current) setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); return () => { ++ticket.current; }; }, [load]);

  /** Aggiorna una fonte e dice che cosa è cambiato; un errore non ferma le altre. */
  async function refreshOne(source: PublicSource): Promise<string> {
    if (source.id === "fx_usd") {
      const result = (await refreshFxRates(["USD"])).results.find((row) => row.currency === "USD");
      if (result?.status === "error") throw new Error(result.message || "Cambio USD/EUR non aggiornato.");
      return result?.status === "updated" ? "cambio USD/EUR aggiornato" : "cambio USD/EUR già all'ultima seduta";
    }
    const result = await refreshFactorSource(source.id);
    return result.updated ? `${source.menuLabel}: ${plural(result.updated, "serie aggiornata", "serie aggiornate")}` : `${source.menuLabel}: nessun dato nuovo`;
  }

  async function refresh(sources: PublicSource[]) {
    setBusy(sources.length === 1 ? sources[0].id : "all");
    setError("");
    setNotice("");
    const done: string[] = [];
    const failed: string[] = [];
    for (const source of sources) {
      try { done.push(await refreshOne(source)); }
      catch (cause) { failed.push(`${source.menuLabel}: ${errorMessage(cause)}`); }
    }
    await load();
    setBusy("");
    if (done.length) setNotice(`${done.join(" · ")}. Le revisioni precedenti restano consultabili.`);
    if (failed.length) setError(failed.join(" "));
  }

  async function saved(item: FactorSeries) {
    setImporting(null);
    setNotice(`Salvata ${item.metadata.name}, revisione ${item.current_revision?.version ?? 1}.`);
    setFilter((old) => (old === "all" || old === "imported" ? old : "all"));
    setOpen(item.id);
    await load();
  }

  async function remove(item: FactorSeries, usedBy: number) {
    if (usedBy) return;
    if (!await confirm({ title: "Elimina serie", message: `Eliminare "${item.metadata.name}" con tutte le sue revisioni? Nessuna configurazione la usa.`, confirmLabel: "Elimina serie", danger: true })) return;
    setError("");
    setNotice("");
    try {
      await deleteFactorSeries(item.id);
      setOpen(null);
      setNotice(`Eliminata ${item.metadata.name}.`);
      await load();
    } catch (cause) { setError(errorMessage(cause)); }
  }

  const refreshable = (source: PublicSource) => source.id === "fx_usd" || isAdmin;
  const available = SOURCES.filter(refreshable);
  return <main className="workspace-page fd-page" data-loading={loading || undefined}>
    <PageHead eyebrow="Analisi" title="Dati e fonti" help={<GuideHelp topic="dati-fattoriali" />}
      meta={<><span>{loading ? "Caricamento…" : `${plural(series.filter((item) => item.current_revision).length, "serie", "serie")} per l'analisi fattoriale e le regressioni`}</span><span>le analisi leggono solo ciò che è salvato qui</span></>}
      actions={<>
        {isAdmin ? <button type="button" className="button" onClick={() => setImporting({ existing: null })}><Icon name="upload" size={13} />Importa CSV</button> : null}
        {isAdmin ? <SplitButton primary icon="refresh" label={busy === "all" ? "Aggiornamento…" : "Aggiorna tutte le fonti"} disabled={Boolean(busy)}
          onClick={() => void refresh(available)} menuLabel="Scegli che cosa aggiornare"
          items={available.map((source) => ({ label: source.menuLabel, hint: source.menuHint, onSelect: () => void refresh([source]) }))} />
          : <span className="small muted">Aggiornamenti e importazioni sono riservati all'amministratore.</span>}
      </>} />
    {error ? <div className="error-banner" role="alert">{error}</div> : null}
    <p role="status" className="fd-status small">{notice}</p>
    <SourcesCard series={series} overview={overview} busy={busy} canRefresh={refreshable} onRefresh={(source) => void refresh([source])} />
    <SeriesCard series={series} overview={overview} filter={filter} onFilter={setFilter}
      open={open} onToggle={(id) => setOpen((old) => (old === id ? null : id))} isAdmin={isAdmin}
      onNewRevision={(item) => setImporting({ existing: item })} onDelete={(item, usedBy) => void remove(item, usedBy)} />
    {importing ? <ImportPanel key={importing.existing?.id ?? "new"} existing={importing.existing} onSaved={saved} onClose={() => setImporting(null)} /> : null}
  </main>;
}
