import { useWealthCrypto, useWealthMode } from "../hooks/useWealthMode";
import { Link } from "react-router-dom";
import { GuideHelp } from "../guide/GuideHelp";
import { useHistoryRefresh } from "../history/HistoryProvider";
import { useCallback, useEffect, useRef, useState } from "react";

import { getWealthHistory, getWealthOverview, loadBenchmarkOptions } from "../api/wealth";
import PageSkeleton from "../components/PageSkeleton";
import WealthView from "../components/WealthView";
import type { BenchmarkOption } from "../components/ValueHistoryPanel";
import { decodeBenchmark } from "../lib/benchmarks";
import { errorMessage } from "../lib/format";
import type { WealthOverview } from "../types/wealth";

export default function WealthOverviewPage() {
  const { includeAccounts, setIncludeAccounts } = useWealthMode();
  const { cryptoEnabled, includeCrypto, setIncludeCrypto } = useWealthCrypto();
  const withCrypto = cryptoEnabled && includeCrypto;
  const [overview, setOverview] = useState<WealthOverview | null>(null);
  const [benchmarks, setBenchmarks] = useState<BenchmarkOption[]>([]);
  const [error, setError] = useState("");

  const fetchHistory = useCallback(
    (start?: string, benchmark?: string) =>
      getWealthHistory(start, decodeBenchmark(benchmark), includeAccounts, withCrypto),
    [includeAccounts, withCrypto]
  );

  const loadSequence = useRef(0);
  useHistoryRefresh(() => { void load(); });
  useEffect(() => {
    void load();
    return () => { loadSequence.current++; };
  }, [includeAccounts, withCrypto]);
  useEffect(() => {
    // Senza opzioni si perde solo la select del confronto, non la pagina.
    loadBenchmarkOptions().then(setBenchmarks, () => undefined);
  }, []);

  async function load() {
    const ticket = ++loadSequence.current;
    setError("");
    try {
      const result = await getWealthOverview(includeAccounts, withCrypto);
      if (ticket === loadSequence.current) setOverview(result);
    } catch (currentError) {
      if (ticket === loadSequence.current) setError(errorMessage(currentError));
    }
  }

  if (!overview) {
    return (
      <main className="workspace-page">
        {error ? (
          <div className="error-banner">{error}</div>
        ) : (
          <PageSkeleton tiles={5} chart rows={3} />
        )}
      </main>
    );
  }

  return (
    <main className="workspace-page">
      {error ? <div className="error-banner">{error}</div> : null}
      {overview.includes_accounts === includeAccounts && !overview.accounts.length && !overview.portfolios.length && !overview.crypto && <section className="panel-surface guide-welcome">
        <h2>{includeAccounts ? "Configura conti e investimenti" : "Aggiungi i tuoi investimenti"}</h2>
        <p>{includeAccounts
          ? "Registra il conto presso il tuo intermediario, collega il portafoglio e scegli come caricare le operazioni."
          : "Crea un portafoglio e carica le operazioni degli strumenti. Per questa vista non serve ricostruire i movimenti di liquidità."}</p>
        <Link to="/guide#preparazione">Inizia dalla guida</Link>
      </section>}
      <WealthView
        help={<GuideHelp topic="patrimonio" />}
        overview={overview}
        includeAccounts={includeAccounts}
        onModeChange={setIncludeAccounts}
        fetchHistory={fetchHistory}
        eyebrow="Patrimonio"
        title="Panoramica"
        historyTitle="Andamento del patrimonio"
        benchmarks={benchmarks}
        // Il patrimonio non e' un elenco di portafogli da tenere allineato qui:
        // e' "tutti i miei", ed e' il backend a saperli.
        refreshScope={{ wealth: true }}
        onRefreshed={load}
        crypto={cryptoEnabled ? { include: includeCrypto, onChange: setIncludeCrypto } : undefined}
      />
    </main>
  );
}
