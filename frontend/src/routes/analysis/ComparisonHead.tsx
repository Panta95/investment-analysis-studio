import { useEffect, useState } from "react";

import SegmentedControl from "../../components/SegmentedControl";
import Icon from "../../components/ui/Icon";
import { PageHead } from "../../components/ui/Layout";
import { MoreMenu, TitleMenu, type MenuItem } from "../../components/ui/Menu";
import { Pill } from "../../components/ui/Pill";
import { usePopover } from "../../components/ui/usePopover";
import ViewTabs from "../../components/ui/ViewTabs";
import { GuideHelp } from "../../guide/GuideHelp";
import { formatDate, plural } from "../../lib/format";
import type { AnalysisCurrencyMode, MaxStartStrategy, RollingWindowPosition } from "../../types/market";
import {
  MAIN_PERIODS,
  PERIOD_PRESETS,
  RESULT_TABS,
  ROLLING_PRESETS,
  rollingPresetKey
} from "./model";
import type { SelectionItem } from "./selection";
import type { AnalysisWorkspace } from "./useAnalysisWorkspace";

/** La linea della voce: lo stesso segno che ha nei grafici. */
export function SeriesLine({ color, dashed }: { color: string; dashed?: boolean }) {
  return <i className={dashed ? "series-line series-line-dashed" : "series-line"} style={{ color }} aria-hidden="true" />;
}

const KIND_TAG: Record<SelectionItem["kind"], string | null> = {
  instrument: null, model: "Modello", benchmark: "Benchmark", real: "Reale",
};

function SelectionChip({ item, menu }: { item: SelectionItem; menu: MenuItem[] }) {
  return <span className="sel-chip">
    <SeriesLine color={item.color} dashed={item.dashed} />
    <b>{item.title}</b>
    {item.leverage !== 1 ? <Pill tone="neutral" plain>leva {String(item.leverage).replace(".", ",")}×</Pill> : null}
    {KIND_TAG[item.kind] ? <span className="type-tag">{KIND_TAG[item.kind]}</span> : null}
    {item.detail && item.detail !== item.title ? <span className="sel-chip-detail" title={item.detail}>{item.detail}</span> : null}
    <MoreMenu label={`Azioni su ${item.title}`} items={menu} />
  </span>;
}

function DatesPopover({ start, end, selected, onDates, onPreset }: {
  start: string;
  end: string;
  selected: string;
  onDates: (start: string, end: string) => void;
  onPreset: (key: string) => void;
}) {
  const { open, toggle, setOpen, rootRef } = usePopover<HTMLDivElement>();
  const [from, setFrom] = useState(start);
  const [to, setTo] = useState(end);
  useEffect(() => { if (open) { setFrom(start); setTo(end); } }, [open, start, end]);
  const other = !MAIN_PERIODS.includes(selected);
  return <div className="popover-root popover-left" ref={rootRef}>
    <button type="button" className={other ? "segmented-extra active" : "segmented-extra"} aria-pressed={other}
      aria-haspopup="true" aria-expanded={open} onClick={toggle}>Date…</button>
    {open ? <div className="popover sel-popover" role="dialog" aria-label="Date del confronto">
      <label className="field-stack">Altri periodi
        <select value={PERIOD_PRESETS.some((item) => item.key === selected) && !MAIN_PERIODS.includes(selected) ? selected : ""}
          onChange={(event) => { if (event.target.value) { onPreset(event.target.value); setOpen(false); } }}>
          <option value="">Scegli…</option>
          {PERIOD_PRESETS.filter((item) => !MAIN_PERIODS.includes(item.key)).map((item) => <option key={item.key} value={item.key}>{item.label}</option>)}
        </select>
      </label>
      <div className="grid-2">
        <label className="field-stack">Dal<input type="date" value={from} max={to} onChange={(event) => setFrom(event.target.value)} /></label>
        <label className="field-stack">Al<input type="date" value={to} min={from} onChange={(event) => setTo(event.target.value)} /></label>
      </div>
      <button type="button" className="button button-small" disabled={!from || !to || from > to}
        onClick={() => { onDates(from, to); setOpen(false); }}>Applica le date</button>
    </div> : null}
  </div>;
}

function ParametersPopover({ strategy, onStrategy, windowKey, onWindow, position, onPosition }: {
  strategy: MaxStartStrategy;
  onStrategy: (value: MaxStartStrategy) => void;
  windowKey: string;
  onWindow: (key: string) => void;
  position: RollingWindowPosition;
  onPosition: (value: RollingWindowPosition) => void;
}) {
  const { open, toggle, rootRef } = usePopover<HTMLDivElement>();
  return <div className="popover-root popover-left" ref={rootRef}>
    <button type="button" className="button button-quiet button-small" aria-haspopup="true" aria-expanded={open} onClick={toggle}>
      Parametri<Icon name="chev" size={12} /></button>
    {open ? <div className="popover sel-popover" role="dialog" aria-label="Parametri del confronto">
      <label className="field-stack">Inizio di "Massimo"
        <select value={strategy} onChange={(event) => onStrategy(event.target.value as MaxStartStrategy)}>
          <option value="newest">Il dato più nuovo che hanno tutte le voci</option>
          <option value="oldest">Il dato più vecchio disponibile</option>
        </select>
        <small>Con il più vecchio, le voci più giovani partono dopo.</small>
      </label>
      <label className="field-stack">Finestra mobile
        <select value={windowKey} onChange={(event) => onWindow(event.target.value)}>
          {ROLLING_PRESETS.some((item) => rollingPresetKey(item.value, item.unit) === windowKey) ? null : <option value={windowKey}>{windowKey}</option>}
          {ROLLING_PRESETS.map((item) => <option key={rollingPresetKey(item.value, item.unit)} value={rollingPresetKey(item.value, item.unit)}>{item.label}</option>)}
        </select>
      </label>
      <label className="field-stack">Data di ogni finestra
        <select value={position} onChange={(event) => onPosition(event.target.value as RollingWindowPosition)}>
          <option value="end">Quella in cui si chiude</option>
          <option value="start">Quella in cui comincia</option>
        </select>
      </label>
    </div> : null}
  </div>;
}

/**
 * La testata del Confronto: l'analisi salvata come titolo, con le altre e
 * "Nuova analisi" nel suo menu; Salva e il menu ⋯. Sotto, la barra della
 * selezione (le voci con il loro segno e un menu, Aggiungi) con periodo, valuta,
 * parametri, lo stato dei risultati e Calcola; poi le linguette dei risultati.
 */
export default function ComparisonHead({ ws, onAdd, onSave, onCoverage, onLeverage, menu }: {
  ws: AnalysisWorkspace;
  onAdd: () => void;
  onSave: () => void;
  onCoverage: (instrumentId?: string) => void;
  onLeverage: (instrumentId: string) => void;
  menu: MenuItem[];
}) {
  const { config, selection, saved, openSaved, savedDirty, analysis, stale, loading, refresh, empty } = ws;
  const title = openSaved?.preset.name ?? "Nuova analisi";
  const titleItems: MenuItem[] = [
    ...saved.map((item) => ({
      label: item.preset.name === openSaved?.preset.name ? <b>{item.preset.name}</b> : item.preset.name,
      hint: `${plural(item.preset.instruments.length + item.preset.portfolioIds.length, "voce", "voci")} · ${item.preset.name === openSaved?.preset.name ? "aperta" : `salvata il ${formatDate(item.updatedAt.slice(0, 10))}`}`,
      onSelect: () => void ws.openAnalysis(item.preset.name),
    })),
    { label: "Nuova analisi", icon: "plus" as const, hint: "parte da una selezione vuota", separated: true, onSelect: () => void ws.newAnalysis() },
  ];
  const lastPrice = analysis ? analysis.instruments.reduce((latest, item) => item.last_date > latest ? item.last_date : latest, "") : "";
  const savedText = !openSaved ? "non salvata" : `salvata il ${formatDate(openSaved.updatedAt.slice(0, 10))}${savedDirty ? " · modificata" : ""}`;

  function chipMenu(item: SelectionItem): MenuItem[] {
    if (item.instrument) {
      const instrument = item.instrument;
      return [
        ...(instrument.cardId ? [{ label: "Apri la scheda", icon: "external" as const, to: `/instruments/${instrument.cardId}` }] : []),
        { label: "Duplica a leva", icon: "plus" as const, hint: "la prima leva libera, 2×, 3×…", onSelect: () => ws.duplicateWithLeverage(instrument.id) },
        { label: "Cambia la leva", icon: "edit" as const, onSelect: () => onLeverage(instrument.id) },
        { label: "Copertura e aggiornamento", icon: "refresh" as const, onSelect: () => onCoverage(instrument.id) },
        { label: "Togli dal confronto", icon: "close" as const, separated: true, onSelect: () => ws.removeInstrument(instrument.id) },
      ];
    }
    const showing = ws.componentPortfolioIds.includes(item.id);
    return [
      item.kind === "real"
        ? { label: "Apri il portafoglio", icon: "external" as const, to: `/portfolios/real/${item.id}` }
        : { label: "Apri il modello", icon: "external" as const, to: `/models/${item.id}` },
      ...(item.kind !== "real" ? [{
        label: showing ? "Nascondi le posizioni" : "Mostra le posizioni",
        icon: "chart" as const,
        hint: showing ? undefined : "una curva per strumento",
        onSelect: () => ws.togglePortfolioComponents(item.id),
      }] : []),
      { label: "Togli dal confronto", icon: "close" as const, separated: true, onSelect: () => ws.togglePortfolio(item.id) },
    ];
  }

  return <div className="page-band full-bleed cmp-band">
    <PageHead
      eyebrow={openSaved ? "Analisi salvata" : "Analisi"}
      title={<TitleMenu label={title} menuLabel={`${title}: altre analisi salvate`} items={titleItems} />}
      help={<GuideHelp topic="analisi" />}
      meta={<>
        <span>{plural(selection.length, "voce", "voci")}</span>
        <span className={savedDirty || (!openSaved && !empty) ? "warn-text" : undefined}>{savedText}</span>
        {lastPrice ? <span>prezzi al {formatDate(lastPrice)}</span> : null}
      </>}
      actions={<>
        <button type="button" className="button" disabled={empty || (Boolean(openSaved) && !savedDirty)} onClick={onSave}>
          {openSaved && savedDirty ? "Salva le modifiche" : "Salva"}
        </button>
        <MoreMenu label="Altre azioni sull'analisi" items={menu} />
      </>}
    />
    <section className="sel-bar" aria-label="Selezione del confronto">
      <div className="sel-chips">
        {selection.map((item) => <SelectionChip key={item.id} item={item} menu={chipMenu(item)} />)}
        <button type="button" className="add-chip" onClick={onAdd}><Icon name="plus" size={12} />Aggiungi</button>
      </div>
      <div className="sel-controls">
        <span className="sel-control">Periodo
          <span className="sel-period">
            <SegmentedControl small ariaLabel="Periodo" value={MAIN_PERIODS.includes(config.selectedPeriodPreset) ? config.selectedPeriodPreset : ""}
              onChange={(key) => { const preset = PERIOD_PRESETS.find((item) => item.key === key); if (preset) void ws.applyPeriodPreset(preset); }}
              options={MAIN_PERIODS.map((key) => ({
                value: key,
                label: PERIOD_PRESETS.find((item) => item.key === key)!.label,
                disabled: key === "max" && (ws.maxRangeLoading || empty),
              }))} />
            <DatesPopover start={config.startDate} end={config.endDate} selected={config.selectedPeriodPreset}
              onDates={ws.setCustomDates}
              onPreset={(key) => { const preset = PERIOD_PRESETS.find((item) => item.key === key); if (preset) void ws.applyPeriodPreset(preset); }} />
          </span>
        </span>
        <span className="sel-control">Valuta
          <SegmentedControl small ariaLabel="Valuta di misura" value={config.currencyMode}
            onChange={(value) => config.setCurrencyMode(value as AnalysisCurrencyMode)}
            options={[{ value: "eur", label: "In euro" }, { value: "native", label: "Di quotazione" }]} />
        </span>
        <ParametersPopover strategy={config.maxRangeStrategy} onStrategy={config.setMaxRangeStrategy}
          windowKey={rollingPresetKey(config.rollingWindowValue, config.rollingWindowUnit)}
          onWindow={(key) => { const preset = ROLLING_PRESETS.find((item) => rollingPresetKey(item.value, item.unit) === key); if (preset) ws.chooseWindow(preset.value, preset.unit); }}
          position={config.rollingWindowPosition} onPosition={ws.choosePosition} />
        <span className="sel-end">
          {analysis ? stale ? <Pill tone="estimate">da ricalcolare</Pill> : <Pill tone="measured">risultati aggiornati</Pill> : null}
          <button type="button" className="button button-primary" disabled={loading || refresh.running || empty} onClick={() => void ws.loadAnalysis()}>
            <Icon name="play" size={12} />{loading ? "Calcolo in corso…" : "Calcola"}
          </button>
        </span>
      </div>
    </section>
    <ViewTabs compact label="Risultati del confronto" tabs={RESULT_TABS} active={ws.tab} onChoose={ws.chooseTab} />
  </div>;
}
