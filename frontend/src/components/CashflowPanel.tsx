import { useHistoryVersion } from "../history/HistoryProvider";
import { useMemo, useState } from "react";

import { getCashflow } from "../api/accounts";
import Caveat from "./Caveat";
import SegmentedControl from "./SegmentedControl";
import Donut from "./ui/Donut";
import { SignedFigure } from "./ui/Figure";
import { Card } from "./ui/Layout";
import type { StackPart } from "./ui/StackBar";
import MonthlyFlowChart from "./charts/MonthlyFlowChart";
import { formatIsoDateParts, todayIsoDate } from "../lib/dates";
import { formatCurrency, formatPercent } from "../lib/format";
import { useAsyncResource } from "../hooks/useAsyncResource";

/** Quanto ho, dove vanno i soldi, e sto mettendo da parte.
 *
 * Riusabile: senza 'accountId' guarda tutti i conti, con 'accountId' uno solo.
 */
type Period = "3m" | "12m" | "ytd";

const PERIODS: { value: Period; label: string }[] = [
  { value: "3m", label: "3 mesi" },
  { value: "12m", label: "12 mesi" },
  { value: "ytd", label: "Anno in corso" }
];

export default function CashflowPanel({
  accountId,
  reloadKey = 0,
  title = "Entrate e uscite"
}: {
  accountId?: string;
  title?: string;
  /** Cambia quando chi ospita il pannello ha modificato dei movimenti. Senza, il
   *  pannello resterebbe fermo su numeri vecchi dopo aver registrato qualcosa: ha un
   *  caricamento suo, e non si accorgerebbe di niente. */
  reloadKey?: number;
}) {
  const [period, setPeriod] = useState<Period>("12m");

  const range = useMemo(() => periodRange(period), [period]);

  const historyVersion = useHistoryVersion();
  const { data, loading, error } = useAsyncResource(
    () => getCashflow({ dateFrom: range.from, dateTo: range.to, accountId }),
    [range.from, range.to, accountId, reloadKey, historyVersion]);

  // Le prime sei voci e le altre insieme: oltre, la ciambella diventa un arcobaleno.
  const expenseParts = useMemo(() => {
    const items = data?.expense_by_category ?? [];
    const head = items.slice(0, 6).map((item, index): StackPart => ({
      key: item.category ?? item.label, label: item.label, value: item.total, color: `var(--chart-${index + 1})`
    }));
    const rest = items.slice(6).reduce((sum, item) => sum + item.total, 0);
    return rest > 0 ? [...head, { key: "rest", label: "Altre spese", value: rest, color: "var(--chart-cash)" }] : head;
  }, [data]);

  return (
    <Card title={title} className="cashflow-card" aside={<SegmentedControl
      options={PERIODS}
      value={period}
      onChange={(value) => setPeriod(value as Period)}
      ariaLabel="Periodo"
      small
    />}>
      {error ? <div className="error-banner">{error}</div> : null}
      {(data?.warnings ?? []).map((warning) => (
        <Caveat kind="limit" key={warning}>
          {warning}
        </Caveat>
      ))}

      <div className="cashflow-cols">
        <dl className="cashflow-figures">
          <div><dt className="label">Entrate</dt><dd className="figure figure-lg">{formatCurrency(data?.income ?? 0)}</dd></div>
          <div><dt className="label">Uscite</dt><dd className="figure figure-lg">{formatCurrency(data?.expense ?? 0)}</dd></div>
          <div>
            <dt className="label">Quanto è rimasto</dt>
            <dd><SignedFigure value={data?.net ?? 0} size="lg" /></dd>
            <dd className="small muted">{data && data.income
              ? `${formatPercent((data.net / data.income) * 100)} di ciò che è entrato`
              : "entrate meno uscite"}</dd>
          </div>
        </dl>
        <div>
          {/* Giroconti e investimenti non sono qui dentro, ed e' voluto: spostare denaro
              fra due conti tuoi non e' una spesa, e comprare un ETF nemmeno. */}
          <span className="label">Dove vanno i soldi</span>
          {expenseParts.length
            ? <Donut label="Uscite per categoria" parts={expenseParts} center={{ value: formatCurrency(data?.expense ?? 0), caption: "uscite" }} />
            : <p className="empty-state">Nessuna uscita nel periodo: quando registrerai delle spese, qui vedrai come si dividono per categoria.</p>}
        </div>
        <div>
          <span className="label">Mese per mese</span>
          <MonthlyFlowChart
            months={data?.months ?? []}
            emptyHint="Registra entrate e uscite dal conto: qui compare il confronto mese per mese."
          />
        </div>
      </div>

      <p className="small muted cashflow-note">
        {loading
          ? "Caricamento…"
          : "I giroconti fra i tuoi conti e gli acquisti di titoli non contano come " +
            "entrate o uscite: spostano denaro, non lo creano e non lo consumano. " +
            "Dividendi e interessi invece sì, e sono al netto della ritenuta."}
      </p>
    </Card>
  );
}

export function periodRange(period: "3m" | "12m" | "ytd"): { from: string; to: string } {
  const today = new Date();
  const to = todayIsoDate();
  if (period === "ytd") {
    return { from: `${today.getFullYear()}-01-01`, to };
  }
  const months = period === "3m" ? 3 : 12;
  // Il primo giorno del mese, non "N mesi fa": il grafico e' mensile, e un periodo che
  // comincia a meta' mese darebbe una prima barra dimezzata che sembra un crollo.
  const start = new Date(today.getFullYear(), today.getMonth() - (months - 1), 1);
  return {
    from: formatIsoDateParts(start.getFullYear(), start.getMonth() + 1, start.getDate()),
    to
  };
}
