import { useEffect, useState } from "react";
import { readAnalysisDraft, writeAnalysisDraft } from "../lib/analysisDraft";
import type { AnalysisInstrument } from "../lib/analysisPreset";
import { isoDateDaysAgo } from "../lib/dates";
import type { AnalysisCurrencyMode, MaxStartStrategy, RollingWindowPosition, RollingWindowUnit } from "../types/market";

export function useAnalysisConfiguration(userId: string) {
  const [draft] = useState(() => readAnalysisDraft(userId));
  const [instruments, setInstruments] = useState<AnalysisInstrument[]>(draft?.instruments ?? []);
  const [selectedPortfolioIds, setSelectedPortfolioIds] = useState<string[]>(
    draft?.portfolioIds ?? [],
  );
  const [componentPortfolioIds, setComponentPortfolioIds] = useState<string[]>(
    draft?.componentPortfolioIds ?? [],
  );
  const [startDate, setStartDate] = useState(draft?.startDate ?? isoDateDaysAgo(365 * 5));
  const [endDate, setEndDate] = useState(draft?.endDate ?? isoDateDaysAgo(0));
  const [selectedPeriodPreset, setSelectedPeriodPreset] = useState(draft?.selectedPeriodPreset ?? "5y");
  const [maxRangeStrategy, setMaxRangeStrategy] =
    useState<MaxStartStrategy>(draft?.maxRangeStrategy ?? "newest");
  const [rollingWindowValue, setRollingWindowValue] = useState(draft?.rollingWindowValue ?? 6);
  const [rollingWindowUnit, setRollingWindowUnit] =
    useState<RollingWindowUnit>(draft?.rollingWindowUnit ?? "month");
  const [rollingWindowPosition, setRollingWindowPosition] =
    useState<RollingWindowPosition>(draft?.rollingWindowPosition ?? "end");
  const [currencyMode, setCurrencyMode] = useState<AnalysisCurrencyMode>(draft?.currencyMode ?? "eur");
  const [hiddenKeys, setHiddenKeys] = useState<Set<string>>(new Set(draft?.hiddenKeys));
  const [savedName, setSavedName] = useState<string | null>(draft?.savedName ?? null);
  useEffect(() => {
    writeAnalysisDraft(userId, {
      id: "draft", name: "Bozza", instruments, portfolioIds: selectedPortfolioIds,
      componentPortfolioIds, startDate, endDate, selectedPeriodPreset, maxRangeStrategy,
      rollingWindowValue, rollingWindowUnit, rollingWindowPosition, currencyMode,
      hiddenKeys: [...hiddenKeys], savedName,
    });
  }, [userId, instruments, selectedPortfolioIds, componentPortfolioIds, startDate, endDate,
    selectedPeriodPreset, maxRangeStrategy, rollingWindowValue, rollingWindowUnit,
    rollingWindowPosition, currencyMode, hiddenKeys, savedName]);
  return { draft, instruments, setInstruments, selectedPortfolioIds, setSelectedPortfolioIds, componentPortfolioIds, setComponentPortfolioIds, startDate, setStartDate, endDate, setEndDate, selectedPeriodPreset, setSelectedPeriodPreset, maxRangeStrategy, setMaxRangeStrategy, rollingWindowValue, setRollingWindowValue, rollingWindowUnit, setRollingWindowUnit, rollingWindowPosition, setRollingWindowPosition, currencyMode, setCurrencyMode, hiddenKeys, setHiddenKeys, savedName, setSavedName };
}
