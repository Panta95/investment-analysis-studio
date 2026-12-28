import { useWealthMode } from "../hooks/useWealthMode";
import { useHistoryRefresh } from "../history/HistoryProvider";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";


import { getGroupHistory, getGroupOverview, getPortfolioGroup, loadBenchmarkOptions } from "../api/wealth";
import PageSkeleton from "../components/PageSkeleton";
import WealthView from "../components/WealthView";
import Icon from "../components/ui/Icon";
import GroupEditor from "./groups/GroupEditor";
import type { BenchmarkOption } from "../components/ValueHistoryPanel";
import { decodeBenchmark } from "../lib/benchmarks";
import { errorMessage } from "../lib/format";
import type { PortfolioGroup, WealthOverview } from "../types/wealth";

export default function GroupDetailPage() {
  const { includeAccounts, setIncludeAccounts } = useWealthMode();
  const { groupId } = useParams();
  const [group, setGroup] = useState<PortfolioGroup | null>(null);
  const [overview, setOverview] = useState<WealthOverview | null>(null);
  const [benchmarks, setBenchmarks] = useState<BenchmarkOption[]>([]);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState(false);

  const fetchHistory = useCallback(
    (start?: string, benchmark?: string) =>
      getGroupHistory(String(groupId), start, decodeBenchmark(benchmark), includeAccounts),
    [groupId, includeAccounts]
  );

  const loadSequence = useRef(0);
  const load = useCallback(async () => {
    const ticket = ++loadSequence.current;
    if (!groupId) return;
    setError("");
    try {
      const [groupData, overviewData] = await Promise.all([
        getPortfolioGroup(groupId),
        getGroupOverview(groupId, includeAccounts)
      ]);
      if (ticket !== loadSequence.current) return;
      setGroup(groupData);
      setOverview(overviewData);
    } catch (currentError) {
      if (ticket === loadSequence.current) setError(errorMessage(currentError));
    }
  }, [groupId, includeAccounts]);

  useHistoryRefresh(() => { void load(); });
  useEffect(() => {
    void load();
    return () => { loadSequence.current++; };
  }, [load]);
  useEffect(() => {
    // Senza opzioni si perde solo la select del confronto, non la pagina.
    loadBenchmarkOptions().then(setBenchmarks, () => undefined);
  }, []);

  if (!overview || !group) {
    return (
      <main className="workspace-page">
        {error ? (
          <div className="error-banner">{error}</div>
        ) : (
          <PageSkeleton tiles={4} chart rows={3} />
        )}
      </main>
    );
  }

  const accounts = new Map(overview.portfolios.filter((item) => item.account_id).map((item) => [item.account_id!, item.account_name ?? "conto"]));
  const meta = <>
    <span>{overview.portfolios.length} {overview.portfolios.length === 1 ? "portafoglio" : "portafogli"}:{" "}
      {overview.portfolios.map((item, index) => <span key={item.portfolio_id}>{index ? ", " : ""}<Link to={`/portfolios/real/${item.portfolio_id}`}>{item.name}</Link></span>)}
    </span>
    {accounts.size ? <span>{accounts.size === 1 ? "conto" : "conti"}{" "}
      {[...accounts].map(([id, name], index) => <span key={id}>{index ? ", " : ""}<Link to={`/accounts/${id}`}>{name}</Link></span>)}
    </span> : null}
    {group.description ? <span>{group.description}</span> : null}
  </>;

  return (
    <main className="workspace-page">
      {error ? <div className="error-banner">{error}</div> : null}
      {editing ? <GroupEditor group={group} onClose={() => setEditing(false)} onSaved={async () => { setEditing(false); await load(); }} /> : null}
      <WealthView
        meta={meta}
        headActions={<button type="button" className="button button-quiet" onClick={() => setEditing(true)}><Icon name="edit" />Modifica</button>}
        overview={overview}
        includeAccounts={includeAccounts}
        onModeChange={setIncludeAccounts}
        fetchHistory={fetchHistory}
        variant="aggregate"
        back={{ to: "/groups", label: "Gruppi" }}
        title={group.name}
        historyTitle="Andamento del gruppo"
        benchmarks={benchmarks}
        refreshScope={{ group_ids: [String(groupId)] }}
        onRefreshed={load}
      />
    </main>
  );
}
