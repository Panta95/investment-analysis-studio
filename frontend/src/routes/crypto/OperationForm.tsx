import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";

import { createCryptoOperation, getCryptoPriceHint, getCryptoTaxCost, getCryptoTaxImpact, updateCryptoOperation } from "../../api/crypto";
import SegmentedControl from "../../components/SegmentedControl";
import Icon from "../../components/ui/Icon";
import SidePanel from "../../components/ui/SidePanel";
import Switch from "../../components/ui/Switch";
import { formatCurrency, formatNumber, errorMessage } from "../../lib/format";
import type { CryptoOperation, LegRole, OperationInput, OperationKind, OperationOptions, PriceHint, TaxAssetCost, TaxImpact, Valuation } from "../../types/crypto";
import { NETWORK_LABELS } from "./format";
import {
  FORM_KINDS, KIND_INFO, dayAndTime, decimalOrNull, fromRomeInput, normalizeDecimal, nowRomeInput, romeYear, signedQuantity, toRomeInput
} from "./operations";

/** Il punto di partenza del modulo: un'operazione da modificare o duplicare, o
 *  una proposta (dalla pagina Verifiche). */
export interface OperationSeed {
  id?: string;
  kind: OperationKind;
  subtype?: string | null;
  at?: string | null;
  legs: { venue_id: string; network?: string | null; asset_id: string; quantity: string; role: LegRole; cost_eur?: string | null }[];
  eur_value?: number | null;
  eur_value_source?: string | null;
  valuation?: Valuation | null;
  relevance?: "auto" | "yes" | "no";
  relevance_note?: string | null;
  declared?: boolean | null;
  adjustment_cost?: "keep" | "exits" | null;
  as_loss?: boolean | null;
  tax_exclusion?: { reason: string } | null;
  reason?: string | null;
  note?: string | null;
  imported?: boolean;
}

export function seedFromOperation(operation: CryptoOperation, duplicate = false): OperationSeed {
  return {
    id: duplicate ? undefined : operation.id,
    kind: operation.kind,
    subtype: operation.subtype,
    at: operation.at,
    legs: operation.legs.map((leg) => ({
      venue_id: leg.venue_id, network: leg.network, asset_id: leg.asset.id,
      quantity: leg.quantity.replace("-", ""), role: leg.role, cost_eur: leg.cost_eur
    })),
    eur_value: operation.eur_value,
    eur_value_source: operation.eur_value_source,
    valuation: operation.valuation,
    relevance: operation.relevance,
    relevance_note: operation.relevance_note,
    declared: operation.declared,
    adjustment_cost: operation.adjustment_cost,
    as_loss: operation.as_loss,
    tax_exclusion: operation.tax_exclusion ? { reason: operation.tax_exclusion.reason } : null,
    reason: operation.reason,
    note: operation.note,
    imported: duplicate ? false : operation.imported,
  };
}

interface Row {
  key: number;
  role: LegRole;
  asset_id: string;
  quantity: string;
  cost: string;
  venue_id: string;
  network: string;
}

const ROLE_WORDS: Partial<Record<OperationKind, Partial<Record<LegRole, string>>>> = {
  buy: { out: "Spende", in: "Riceve", fee: "Commissione" },
  sell: { out: "Cede", in: "Riceve", fee: "Commissione" },
  swap: { out: "Cede", in: "Riceve", fee: "Commissione" },
  reward: { in: "Riceve", fee: "Commissione" },
  spend: { out: "Esce", fee: "Commissione" },
  fee: { fee: "Commissione", out: "Esce" },
  adjustment: { in: "In più", out: "In meno" },
  opening: { in: "Saldo" },
};

const REWARD_SUBTYPES = [
  { value: "staking", label: "Staking" }, { value: "interest", label: "Interessi" }, { value: "airdrop", label: "Airdrop" },
  { value: "cashback", label: "Cashback" }, { value: "pool", label: "Pool" },
];
const SPEND_REASONS = ["Truffa", "Furto", "Regalo", "Altro"];
/** I tipi che si possono escludere dalla tassazione: hanno un risultato fiscale. */
const EXCLUDABLE: OperationKind[] = ["reward", "sell", "swap"];

let nextKey = 1;
const newRow = (role: LegRole, patch: Partial<Row> = {}): Row => ({ key: nextKey++, role, asset_id: "", quantity: "", cost: "", venue_id: "", network: "", ...patch });

function defaultRows(kind: OperationKind, euro: string): Row[] {
  switch (kind) {
    case "buy": return [newRow("out", { asset_id: euro }), newRow("in")];
    case "sell": return [newRow("out"), newRow("in", { asset_id: euro })];
    case "swap": return [newRow("out"), newRow("in")];
    case "reward": case "opening": return [newRow("in")];
    case "spend": return [newRow("out")];
    case "fee": return [newRow("fee")];
    case "adjustment": return [newRow("in")];
    case "transfer": return [newRow("out"), newRow("in"), newRow("fee")];
  }
}

function plain(value: string): string {
  return value.replace("-", "");
}

export default function OperationForm({ options, seed, onClose, onSaved }: {
  options: OperationOptions;
  seed?: OperationSeed | null;
  onClose: () => void;
  onSaved: (operation: CryptoOperation, again: boolean) => void;
}) {
  const editing = Boolean(seed?.id);
  const euro = options.assets.find((asset) => asset.kind === "fiat" && asset.fiat_currency === "EUR")?.id ?? "";
  const venues = options.venues.filter((venue) => !venue.archived || seed?.legs.some((leg) => leg.venue_id === venue.id));
  const assets = useMemo(() => [...options.assets].sort((a, b) => a.symbol.localeCompare(b.symbol)), [options.assets]);
  const assetById = useMemo(() => new Map(options.assets.map((asset) => [asset.id, asset])), [options.assets]);
  const venueById = useMemo(() => new Map(options.venues.map((venue) => [venue.id, venue])), [options.venues]);

  const initial = useMemo(() => buildInitial(seed, euro, ""), []);
  const [kind, setKind] = useState<OperationKind>(initial.kind);
  const [subtype, setSubtype] = useState<string>(initial.subtype);
  const [atInput, setAtInput] = useState(initial.at);
  const [impact, setImpact] = useState<TaxImpact | null>(null);
  const [closedConfirmed, setClosedConfirmed] = useState(false);
  const [note, setNote] = useState(initial.note);
  const [reason, setReason] = useState(initial.reason);
  const [venueId, setVenueId] = useState(initial.venue);
  const [network, setNetwork] = useState(initial.network);
  const [toVenueId, setToVenueId] = useState(initial.toVenue);
  const [toNetwork, setToNetwork] = useState(initial.toNetwork);
  const [rows, setRows] = useState<Row[]>(initial.rows);
  const [perRowVenue] = useState(initial.perRowVenue);
  const [value, setValue] = useState(initial.value);
  const [valuation, setValuation] = useState<Valuation | "manual">(initial.valuation);
  const [relevance, setRelevance] = useState<"auto" | "yes" | "no">(initial.relevance);
  const [relevanceNote, setRelevanceNote] = useState(initial.relevanceNote);
  const [declared, setDeclared] = useState(initial.declared);
  const [adjustmentCost, setAdjustmentCost] = useState<"keep" | "exits">(initial.adjustmentCost);
  const [direction, setDirection] = useState<"internal" | "deposit" | "withdrawal">(initial.direction);
  const [spendReason, setSpendReason] = useState(initial.spendReason);
  const [asLoss, setAsLoss] = useState<boolean | null>(initial.asLoss);
  const [excluded, setExcluded] = useState(initial.exclusion != null);
  const [exclusionReason, setExclusionReason] = useState(initial.exclusion ?? "");
  // Rettifica di costo: il costo degli strati a quella data (senza questa
  // operazione, se la si modifica) e il costo nuovo che si scrive.
  const costOnly = kind === "adjustment" && subtype === "cost";
  const [newCost, setNewCost] = useState("");
  const [costInfo, setCostInfo] = useState<TaxAssetCost | null>(null);
  const costTicket = useRef(0);
  const seededCost = useRef(false);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [hint, setHint] = useState<PriceHint | null>(null);
  const hintTicket = useRef(0);

  const kinds = options.empty && !editing ? [...FORM_KINDS, "opening" as OperationKind] : FORM_KINDS;
  const atUtc = fromRomeInput(atInput);

  function switchKind(next: OperationKind) {
    if (next === kind) return;
    setKind(next);
    setSubtype(next === "reward" ? "staking" : "");
    setRows(defaultRows(next, euro));
    setExcluded(false);
    setNewCost("");
    setValue("");
    setRelevance("auto");
    setError("");
    if (next === "transfer") setDirection("internal");
  }

  const updateRow = (key: number, patch: Partial<Row>) => setRows((current) => current.map((row) => row.key === key ? { ...row, ...patch } : row));
  const removeRow = (key: number) => setRows((current) => current.filter((row) => row.key !== key));
  const addRow = (role: LegRole) => setRows((current) => [...current, newRow(role, role === "in" && kind === "buy" ? {} : {})]);

  // Il prezzo del giorno dell'asset principale: controllo dell'acquisto, proposta del provento e dello scambio.
  const mainAsset = (kind === "buy" || kind === "swap" || kind === "reward")
    ? rows.find((row) => row.role === "in")?.asset_id
    : kind === "sell" ? rows.find((row) => row.role === "out")?.asset_id : undefined;
  useEffect(() => {
    const ticket = ++hintTicket.current;
    if (!mainAsset || !atUtc || assetById.get(mainAsset)?.kind === "fiat") { setHint(null); return; }
    const controller = new AbortController();
    getCryptoPriceHint(mainAsset, atUtc, controller.signal)
      .then((payload) => { if (ticket === hintTicket.current) setHint(payload); })
      .catch(() => { if (ticket === hintTicket.current) setHint(null); });
    return () => controller.abort();
  }, [mainAsset, atUtc, assetById]);

  const costAsset = costOnly ? rows[0]?.asset_id ?? "" : "";
  useEffect(() => {
    const ticket = ++costTicket.current;
    if (!costAsset || !atUtc) { setCostInfo(null); return; }
    const controller = new AbortController();
    getCryptoTaxCost(costAsset, atUtc, seed?.id, controller.signal)
      .then((payload) => {
        if (ticket !== costTicket.current) return;
        setCostInfo(payload);
        // Modificando una rettifica: il costo nuovo è quello di prima più la differenza salvata.
        if (!seededCost.current && seed?.kind === "adjustment" && seed.subtype === "cost") {
          seededCost.current = true;
          const saved = Number(seed.legs[0]?.cost_eur ?? 0);
          setNewCost(formatNumber(Number(payload.cost_exact) + saved, 2).replace(/\./g, ""));
        }
      })
      .catch(() => { if (ticket === costTicket.current) setCostInfo(null); });
    return () => controller.abort();
  }, [costAsset, atUtc, seed]);
  const newCostValue = decimalOrNull(newCost);
  const costDelta = costOnly && costInfo && newCostValue != null ? newCostValue - Number(costInfo.cost_exact) : null;

  const venueNetworks = (id: string) => venueById.get(id)?.networks ?? [];
  const showNetwork = (id: string, current: string) => venueById.get(id)?.kind === "wallet" || Boolean(current);

  // ---------------------------------------------------------------- gambe e controlli
  const legs = useMemo(() => buildLegs(), [kind, rows, venueId, network, toVenueId, toNetwork, direction, subtype, costDelta]);
  function buildLegs(): OperationInput["legs"] {
    if (kind === "transfer") {
      const out = rows.find((row) => row.role === "out");
      const inn = rows.find((row) => row.role === "in");
      const fee = rows.find((row) => row.role === "fee");
      const asset = out?.asset_id || inn?.asset_id || "";
      const list: OperationInput["legs"] = [];
      if (direction !== "deposit" && out?.quantity) list.push({ venue_id: venueId, network: network || null, asset_id: asset, quantity: normalizeDecimal(out.quantity), role: "out" });
      if (direction !== "withdrawal") {
        const received = direction === "internal" ? (inn?.quantity || out?.quantity || "") : (inn?.quantity ?? "");
        if (received) list.push({ venue_id: direction === "internal" ? toVenueId : venueId, network: (direction === "internal" ? toNetwork : network) || null, asset_id: asset, quantity: normalizeDecimal(received), role: "in" });
      }
      if (fee?.quantity) list.push({ venue_id: venueId, network: network || null, asset_id: asset, quantity: normalizeDecimal(fee.quantity), role: "fee" });
      return list;
    }
    if (costOnly) {
      const row = rows[0];
      if (!row?.asset_id) return [];
      return [{
        venue_id: perRowVenue ? row.venue_id : venueId, network: (perRowVenue ? row.network : network) || null, asset_id: row.asset_id,
        quantity: "0", role: "in", cost_eur: costDelta != null ? deltaText(costDelta) : null,
      }];
    }
    return rows
      .filter((row) => !(kind === "sell" && subtype === "payment" && row.role === "in"))
      .filter((row) => row.asset_id || row.quantity)
      .map((row) => ({
        venue_id: perRowVenue ? row.venue_id : venueId,
        network: (perRowVenue ? row.network : network) || null,
        asset_id: row.asset_id,
        quantity: normalizeDecimal(row.quantity),
        role: row.role,
        cost_eur: row.role === "in" && (kind === "adjustment" || kind === "opening") && row.cost.trim() ? normalizeDecimal(row.cost) : null,
      }));
  }

  const transferProblem = useMemo(() => {
    if (kind !== "transfer" || direction !== "internal") return null;
    const out = decimalOrNull(rows.find((row) => row.role === "out")?.quantity ?? "");
    const received = decimalOrNull(rows.find((row) => row.role === "in")?.quantity ?? "");
    if (out == null || received == null || received <= out * (1 + 1e-10)) return null;
    const symbol = assetById.get(rows.find((row) => row.role === "out")?.asset_id ?? "")?.symbol ?? "";
    return `Arriva più di quanto parte: ${formatNumber(received - out, 8)} ${symbol} in più. Un trasferimento non crea monete.`;
  }, [kind, direction, rows, assetById]);

  const fiatOut = kind === "buy" ? decimalOrNull(rows.find((row) => row.role === "out")?.quantity ?? "") : null;
  const fiatIn = kind === "sell" && subtype !== "payment" ? decimalOrNull(rows.find((row) => row.role === "in")?.quantity ?? "") : null;
  const mainQuantity = decimalOrNull(rows.find((row) => row.role === (kind === "sell" ? "out" : "in"))?.quantity ?? "");
  const dayPrice = valuation === "month_average" && kind === "reward" ? hint?.month_average_eur ?? null : hint?.price_eur ?? null;
  const proposed = dayPrice != null && mainQuantity != null ? Math.round(dayPrice * mainQuantity * 100) / 100 : null;
  const paidPrice = kind === "buy" && fiatOut != null && mainQuantity ? fiatOut / mainQuantity : null;
  const gap = paidPrice != null && hint?.price_eur ? paidPrice / hint.price_eur - 1 : null;

  const autoRelevance = useMemo(() => {
    if (kind === "sell") return subtype === "payment" ? "rilevante: pagamento in cripto" : "rilevante: cessione contro euro";
    if (kind !== "swap") return null;
    const received = rows.filter((row) => row.role === "in").map((row) => assetById.get(row.asset_id)).filter(Boolean);
    const day = atInput.slice(0, 10);
    const since = (asset: (typeof received)[number]) => asset!.swap_relevant_from && asset!.swap_relevant_from > "1970-01-01" ? ` dal ${asset!.swap_relevant_from.split("-").reverse().join("/")}` : "";
    const marked = received.filter((asset) => asset!.swap_relevant_from && (!day || day >= asset!.swap_relevant_from));
    if (marked.length) return `rilevante: ${marked.map((asset) => `${asset!.symbol} è «scambio rilevante»${since(asset)}`).join(", ")}`;
    const later = received.filter((asset) => asset!.swap_relevant_from);
    if (later.length) return `non rilevante: ${later.map((asset) => `${asset!.symbol} è «scambio rilevante» solo${since(asset)}`).join(", ")}`;
    const symbols = received.map((asset) => asset!.symbol).join(", ");
    return symbols ? `non rilevante: ${symbols} non è marcato «scambio rilevante» in Asset e prezzi` : "non rilevante, salvo un asset marcato «scambio rilevante»";
  }, [kind, subtype, rows, assetById, atInput]);

  function payload(): OperationInput | string {
    if (!atUtc) return "Indica data e ora.";
    if (!venueId && !perRowVenue) return "Scegli la venue.";
    if (kind === "transfer" && direction === "internal" && !toVenueId) return "Scegli la venue di arrivo.";
    if (!legs.length) return "Scrivi almeno una quantità.";
    if (legs.some((leg) => !leg.asset_id)) return "Scegli l'asset di ogni gamba.";
    if (costOnly) {
      if (newCostValue == null || newCostValue < 0) return "Scrivi il costo nuovo, in euro.";
      if (!costInfo) return "Aspetta il costo degli strati a quella data.";
      if (costDelta == null || Math.abs(costDelta) < 0.005) return "Il costo nuovo è uguale a quello di oggi: non c'è niente da rettificare.";
    } else if (legs.some((leg) => !(decimalOrNull(leg.quantity) ?? 0))) return "Le quantità sono numeri maggiori di zero.";
    if (transferProblem) return transferProblem;
    let eurValue: string | null = null;
    let valuationOut: Valuation | null = null;
    if (kind === "buy") eurValue = fiatOut != null ? String(fiatOut) : null;
    else if (kind === "sell" && subtype !== "payment") eurValue = fiatIn != null ? String(fiatIn) : null;
    else if (kind === "reward") {
      if (value.trim()) eurValue = normalizeDecimal(value);
      else if (valuation !== "manual") valuationOut = valuation;
    } else if (value.trim()) eurValue = normalizeDecimal(value);
    else if ((kind === "swap" || kind === "sell") && proposed != null) eurValue = String(proposed);
    if (kind === "reward" && valuation !== "manual" && !valuationOut) valuationOut = valuation;
    const finalReason = kind === "spend" ? [spendReason, reason.trim()].filter(Boolean).join(": ") : reason.trim();
    if ((kind === "adjustment" || kind === "spend") && !reason.trim()) return "Scrivi il motivo: resta nel registro.";
    if (relevance !== "auto" && !relevanceNote.trim()) return "Forzare la rilevanza chiede una nota.";
    const exclusion = excluded && EXCLUDABLE.includes(kind) ? exclusionReason.trim() : null;
    if (exclusion === "") return "Un'esclusione chiede il motivo: resta nel registro.";
    return {
      kind,
      subtype: kind === "transfer" ? (direction === "internal" ? null : direction) : subtype || null,
      at: atUtc,
      legs,
      eur_value: eurValue,
      valuation: valuationOut,
      relevance: kind === "swap" || kind === "sell" ? relevance : "auto",
      relevance_note: relevance !== "auto" ? relevanceNote.trim() : null,
      declared: kind === "reward" ? declared : null,
      adjustment_cost: kind === "adjustment" && !costOnly && legs[0]?.role === "out" ? adjustmentCost : null,
      as_loss: kind === "spend" ? asLoss : null,
      tax_exclusion: exclusion ? { reason: exclusion } : null,
      reason: finalReason || null,
      note: note.trim() || null,
    };
  }

  // Una data in un anno chiuso (giro C8): avviso, cosa cambia nel ricalcolo, conferma.
  const closedOrigin = new Map((options.closed_years ?? []).map((item) => [item.year, item.origin]));
  const touchedClosed = [...new Set([atUtc ? romeYear(atUtc) : null, seed?.id && seed.at ? romeYear(seed.at) : null])]
    .filter((year): year is number => year != null && closedOrigin.has(year));
  const draft = touchedClosed.length ? payload() : null;
  const draftKey = draft && typeof draft === "object" ? JSON.stringify(draft) : "";
  const closedKey = touchedClosed.join(",");
  useEffect(() => { setClosedConfirmed(false); }, [closedKey]);
  useEffect(() => {
    if (!draftKey) { setImpact(null); return; }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      getCryptoTaxImpact({ operation: JSON.parse(draftKey) as OperationInput, operation_id: seed?.id ?? null }, controller.signal)
        .then(setImpact)
        .catch(() => { if (!controller.signal.aborted) setImpact(null); });
    }, 400);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [draftKey, seed?.id]);

  async function submit(event: FormEvent, again = false) {
    event.preventDefault();
    const body = payload();
    if (typeof body === "string") { setError(body); return; }
    if (touchedClosed.length && !closedConfirmed) { setError(`Il ${touchedClosed.join(" e il ")} è chiuso: conferma sotto che vuoi cambiarlo.`); return; }
    setSaving(true);
    setError("");
    try {
      const saved = editing && seed?.id ? await updateCryptoOperation(seed.id, body) : await createCryptoOperation(body);
      onSaved(saved, again);
      if (again) {
        setRows(defaultRows(kind, euro));
        setValue("");
        setNote("");
        setReason("");
        setNewCost("");
        setExcluded(false);
        setExclusionReason("");
      }
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setSaving(false);
    }
  }

  // ---------------------------------------------------------------- vista
  const words = ROLE_WORDS[kind] ?? {};
  const assetOptions = (role: LegRole) => assets.filter((asset) =>
    kind === "buy" && role === "out" ? asset.kind === "fiat" : kind === "sell" && role === "in" ? asset.kind === "fiat" : true);
  const venueSelect = (label: string, id: string, onVenue: (value: string) => void, net: string, onNet: (value: string) => void, hintText?: string) =>
    <div className="op-f2">
      <label className="field-stack compact-field"><span>{label}</span>
        <select aria-label={label} value={id} onChange={(event) => { onVenue(event.target.value); onNet(""); }}>
          <option value="">Scegli…</option>
          {venues.map((venue) => <option key={venue.id} value={venue.id}>{venue.name}{venue.archived ? " (archiviata)" : ""}</option>)}
        </select>
        {hintText ? <small className="field-hint">{hintText}</small> : null}
      </label>
      {showNetwork(id, net) ? <label className="field-stack compact-field"><span>Rete</span>
        <select aria-label={label === "A" ? "Rete di arrivo" : "Rete"} value={net} onChange={(event) => onNet(event.target.value)}>
          <option value="">— non indicata</option>
          {[...new Set([...venueNetworks(id), ...(net ? [net] : [])])].map((item) => <option key={item} value={item}>{NETWORK_LABELS[item] ?? item}</option>)}
        </select>
        <small className="field-hint">serve al confronto con i saldi letti</small>
      </label> : <span />}
    </div>;

  const recap = costOnly ? [] : legs.filter((leg) => leg.asset_id && leg.quantity);
  const title = editing ? "Modifica operazione" : "Nuova operazione";
  return <SidePanel title={title} onClose={onClose} wide focusField
    footer={<>
      <span className="op-footer-note">Controlli: quantità positive, venue tue, data non futura, un trasferimento non crea monete.</span>
      <button type="button" className="button button-quiet" onClick={onClose}>Annulla</button>
      {!editing ? <button type="button" className="button" disabled={saving} onClick={(event) => void submit(event, true)}>Registra e continua</button> : null}
      <button type="submit" form="operation-form" className="button button-primary" disabled={saving || Boolean(transferProblem) || (touchedClosed.length > 0 && !closedConfirmed)}>
        {touchedClosed.length ? `Salva nel ${touchedClosed.join(" e nel ")}` : editing ? "Salva" : "Registra"}</button>
    </>}>
    <form id="operation-form" className="panel-form op-form" onSubmit={(event) => void submit(event)}>
      {!editing ? <div className="kind-tabs" role="group" aria-label="Tipo">
        {kinds.map((item) => <button type="button" key={item} aria-pressed={item === kind} onClick={() => switchKind(item)}>
          <i style={{ background: KIND_INFO[item].color }} />{KIND_INFO[item].label}
        </button>)}
      </div> : <p className="op-kind-fixed"><span className="op-type"><i style={{ background: KIND_INFO[kind].color }} />{KIND_INFO[kind].label}</span></p>}
      <p className="kind-help">{KIND_INFO[kind].help}</p>
      {seed?.imported ? <p className="panel-note">Operazione importata: se la modifichi, un nuovo import della stessa riga te la mostra come «cambiata» e chiede quale tenere.</p> : null}

      {kind === "reward" ? <SegmentedControl small ariaLabel="Sottotipo" value={subtype} onChange={setSubtype} options={REWARD_SUBTYPES} /> : null}
      {kind === "transfer" && !editing ? <SegmentedControl small ariaLabel="Verso" value={direction} onChange={(next) => setDirection(next as typeof direction)}
        options={[{ value: "internal", label: "Fra venue tue" }, { value: "deposit", label: "Versamento dall'esterno" }, { value: "withdrawal", label: "Prelievo verso l'esterno" }]} /> : null}
      {kind === "adjustment" && !(editing && costOnly) ? <SegmentedControl small ariaLabel="Verso" value={costOnly ? "cost" : rows[0]?.role === "out" ? "out" : "in"}
        onChange={(next) => {
          setSubtype(next === "cost" ? "cost" : "");
          setRows((current) => current.map((row, index) => index === 0 ? { ...row, role: next === "out" ? "out" : "in", quantity: next === "cost" ? "" : row.quantity, cost: "" } : row));
        }}
        options={[{ value: "in", label: "In più" }, { value: "out", label: "In meno" }, { value: "cost", label: "Solo il costo" }]} /> : null}

      <div className="op-f2">
        <label className="field-stack compact-field"><span>Data e ora</span>
          <input type="datetime-local" aria-label="Data e ora" value={atInput} onChange={(event) => setAtInput(event.target.value)} />
          <small className="field-hint">{atUtc ? `ora italiana · ${dayAndTime(atUtc, "UTC").day.slice(0, 5)} ${dayAndTime(atUtc, "UTC").time} UTC` : "ora italiana"}{kind === "adjustment" ? (costOnly ? " · tocca gli strati aperti a quella data" : " · è anche la data dello strato") : ""}</small>
        </label>
        <label className="field-stack compact-field"><span>Nota</span>
          <input aria-label="Nota" value={note} maxLength={1000} placeholder="facoltativa" onChange={(event) => setNote(event.target.value)} />
        </label>
      </div>

      {kind === "transfer" ? <>
        {venueSelect(direction === "deposit" ? "Venue di arrivo" : "Da", venueId, setVenueId, network, setNetwork)}
        {direction === "internal" ? venueSelect("A", toVenueId, setToVenueId, toNetwork, setToNetwork) : null}
        <TransferFields rows={rows} direction={direction} assets={assets} updateRow={updateRow} problem={transferProblem} />
      </> : <>
        {!perRowVenue ? venueSelect("Venue", venueId, setVenueId, network, setNetwork) : null}
        <div className="form-sect">
          <div className="sect-label">{kind === "swap" ? "Gambe" : costOnly ? "Asset" : "Quantità"}</div>
          <div className="leg-editor">
            {rows.filter((row) => !(kind === "sell" && subtype === "payment" && row.role === "in")).map((row) => <div className={`leg-row${perRowVenue ? " leg-row-wide" : ""}`} key={row.key}>
              <span className={`dir dir-${row.role}`}>{costOnly ? "Costo di" : words[row.role] ?? row.role}</span>
              {perRowVenue ? <select aria-label="Venue" value={row.venue_id} onChange={(event) => updateRow(row.key, { venue_id: event.target.value })}>
                {venues.map((venue) => <option key={venue.id} value={venue.id}>{venue.name}</option>)}
              </select> : null}
              <select aria-label="Asset" value={row.asset_id} onChange={(event) => updateRow(row.key, { asset_id: event.target.value })}>
                <option value="">Asset…</option>
                {assetOptions(row.role).map((asset) => <option key={asset.id} value={asset.id}>{asset.symbol} · {asset.name}</option>)}
              </select>
              {costOnly ? <span /> : <input className="mono" inputMode="decimal" aria-label="Quantità" placeholder="quantità" value={row.quantity} onChange={(event) => updateRow(row.key, { quantity: event.target.value })} />}
              {(kind === "adjustment" || kind === "opening") && row.role === "in" && !costOnly
                ? <input className="mono" inputMode="decimal" aria-label="Costo in euro" placeholder="costo € (vuoto = zero)" value={row.cost} onChange={(event) => updateRow(row.key, { cost: event.target.value })} />
                : null}
              {removable(kind, rows, row) ? <button type="button" className="icon-button" aria-label="Togli" onClick={() => removeRow(row.key)}><Icon name="close" size={14} /></button> : <span />}
            </div>)}
            <div className="leg-add">
              {kind === "swap" ? <><button type="button" className="button button-quiet" onClick={() => addRow("out")}><Icon name="plus" size={13} />Asset ceduto</button>
                <button type="button" className="button button-quiet" onClick={() => addRow("in")}><Icon name="plus" size={13} />Asset ricevuto</button></> : null}
              {kind === "opening" ? <button type="button" className="button button-quiet" onClick={() => addRow("in")}><Icon name="plus" size={13} />Un altro asset</button> : null}
              {["buy", "sell", "swap", "reward", "spend"].includes(kind) && !rows.some((row) => row.role === "fee")
                ? <button type="button" className="button button-quiet" onClick={() => addRow("fee")}><Icon name="plus" size={13} />Commissione</button> : null}
            </div>
          </div>
          {kind === "buy" ? <small className="field-hint">La quantità ricevuta è netta, come nell'estratto; una commissione in euro entra nel costo.</small> : null}
        </div>
      </>}

      {kind === "sell" ? <Switch checked={subtype === "payment"} onChange={(on) => setSubtype(on ? "payment" : "")}><span className="switch-text">
        È un pagamento<span className="sub">Gli euro vanno subito a pagare qualcosa (per esempio il bollo trattenuto in BNB) e non restano sulla venue. Resta una cessione.</span></span></Switch> : null}

      {kind === "reward" ? <div className="op-f2">
        <label className="field-stack compact-field"><span>Valore</span>
          <input className="mono" inputMode="decimal" aria-label="Valore" value={value} placeholder={proposed != null ? `${formatNumber(proposed, 2)} € proposto` : "€"} onChange={(event) => setValue(event.target.value)} />
          <small className="field-hint">{dayPrice != null
            ? `${valuation === "month_average" ? "media del mese" : `chiusura del ${hint ? hint.date.split("-").reverse().join("/") : ""}`}: ${formatCurrency(dayPrice)} per unità. Vuoto: lo calcola l'app.`
            : "Senza prezzi in cache: scrivilo a mano, o resta «da valutare»."}</small>
        </label>
        <label className="field-stack compact-field"><span>Come si valuta</span>
          <select value={valuation} onChange={(event) => setValuation(event.target.value as Valuation | "manual")}>
            <option value="daily_close">Prezzo di chiusura del giorno</option>
            <option value="month_average">Media del mese</option>
            <option value="manual">A mano</option>
          </select>
          <small className="field-hint">la media del mese è per gli interessi sommati per mese</small>
        </label>
      </div> : null}
      {kind === "reward" ? <Switch checked={declared} onChange={setDeclared}><span className="switch-text">Dichiarato<span className="sub">È reddito dell'anno e il suo valore diventa il costo di carico. Spento: nasce a costo zero, come i proventi del 2025.</span></span></Switch> : null}

      {kind === "swap" || (kind === "sell" && subtype === "payment") || kind === "spend" ? <div className="op-f2">
        <label className="field-stack compact-field"><span>Controvalore</span>
          <input className="mono" inputMode="decimal" aria-label="Controvalore" value={value} placeholder={proposed != null ? `${formatNumber(proposed, 2)} € proposto` : "€"} onChange={(event) => setValue(event.target.value)} />
          <small className="field-hint">{proposed != null ? `proposto: ${kind === "swap" ? "l'asset ricevuto" : "l'asset ceduto"} al prezzo del giorno` : "facoltativo"}</small>
        </label>
        {kind === "swap" ? <label className="field-stack compact-field"><span>Ripartizione del costo</span>
          <select disabled><option>{rows.filter((row) => row.role === "in").length > 1 ? "in proporzione al valore" : "— un solo asset ricevuto"}</option></select>
          <small className="field-hint">con più asset ricevuti: in proporzione al valore del giorno</small>
        </label> : kind === "spend" ? <label className="field-stack compact-field"><span>Motivo</span>
          <select value={spendReason} onChange={(event) => setSpendReason(event.target.value)}>{SPEND_REASONS.map((item) => <option key={item}>{item}</option>)}</select>
        </label> : <span />}
      </div> : null}

      {kind === "spend" || kind === "adjustment" || kind === "fee" || (kind === "sell" && subtype === "payment") ? <label className="field-stack compact-field">
        <span>{kind === "spend" ? "Che cosa è successo" : kind === "fee" ? "Per che cosa" : kind === "sell" ? "Che cosa paga" : "Motivo"}</span>
        <textarea rows={2} value={reason} maxLength={1000} onChange={(event) => setReason(event.target.value)}
          placeholder={kind === "fee" ? "Approvazione del contratto, invio fallito…" : ""} />
        <small className="field-hint">{kind === "fee" ? "la commissione di un acquisto, uno scambio o un invio si scrive lì, non qui" : kind === "sell" ? "facoltativo" : "obbligatorio: resta nel registro"}</small>
      </label> : null}

      {costOnly ? <div className="op-f2">
        <label className="field-stack compact-field"><span>Costo nuovo</span>
          <input className="mono" inputMode="decimal" aria-label="Costo nuovo" value={newCost} placeholder="€" onChange={(event) => setNewCost(event.target.value)} />
          <small className="field-hint">{costInfo
            ? `oggi a quella data: ${formatCurrency(costInfo.cost_eur)} su ${costInfo.lots === 1 ? "1 strato" : `${costInfo.lots} strati`}`
            : costAsset ? "calcolo il costo degli strati…" : "scegli l'asset"}</small>
        </label>
        <div className="field-stack compact-field"><span>Differenza</span>
          <span className={`figure ctax-delta${costDelta != null && costDelta < 0 ? " loss" : ""}`}>{costDelta != null ? `${costDelta >= 0 ? "+" : "−"}${formatCurrency(Math.abs(costDelta))}` : "—"}</span>
          <small className="field-hint">si salva la differenza: resta valida se il registro cambia</small>
        </div>
      </div> : null}

      {kind === "adjustment" && !costOnly && rows[0]?.role === "out" ? <div className="field-stack compact-field"><span>Il costo</span>
        <SegmentedControl small ariaLabel="Il costo" value={adjustmentCost} onChange={(next) => setAdjustmentCost(next as "keep" | "exits")}
          options={[{ value: "keep", label: "Resta sull'asset" }, { value: "exits", label: "Esce con la quantità" }]} />
      </div> : null}
      {kind === "adjustment" ? <p className="note-box"><Icon name="help" size={16} /><span>{costOnly
        ? <>Una rettifica di costo <b>non cambia le quantità</b>: cambia il costo degli strati aperti a quella data, in proporzione alla quantità (ogni unità riceve la stessa quota). In meno nessuno strato scende sotto zero. Per spostare costo da un asset a un altro, due rettifiche.</>
        : <>Una rettifica <b>non è un provento</b>: non entra nei redditi. In meno, il costo resta sull&apos;asset (come nell&apos;Excel) oppure esce con la quantità.</>}</span></p> : null}

      {kind === "swap" || kind === "sell" ? <div className="form-sect">
        <div className="sect-label">Rilevanza fiscale</div>
        <div className="seg-row">
          <SegmentedControl small ariaLabel="Rilevanza" value={relevance} onChange={(next) => setRelevance(next as typeof relevance)}
            options={[{ value: "auto", label: "Auto" }, { value: "yes", label: "Rilevante" }, { value: "no", label: "Non rilevante" }]} />
          {relevance === "auto" && autoRelevance ? <span className="field-hint">Auto: <b>{autoRelevance}</b>.</span> : null}
        </div>
        {relevance !== "auto" ? <label className="field-stack compact-field"><span>Nota</span>
          <input value={relevanceNote} maxLength={1000} placeholder="perché la forzi" onChange={(event) => setRelevanceNote(event.target.value)} />
        </label> : null}
        <small className="field-hint">Forzarla chiede una nota. Gli effetti sugli strati si vedono in Fisco.</small>
      </div> : null}

      {touchedClosed.length ? <ClosedYearNotice years={touchedClosed} origins={closedOrigin} impact={draftKey ? impact : null} ready={Boolean(draftKey)}
        confirmed={closedConfirmed} onConfirm={setClosedConfirmed} /> : null}

      {recap.length ? <div className="recap">
        <div className="recap-title">Cosa si registra</div>
        {recap.map((leg, index) => {
          const asset = assetById.get(leg.asset_id);
          const signed = leg.role === "in" ? leg.quantity : `-${plain(leg.quantity)}`;
          return <div key={index}><span>{venueById.get(leg.venue_id)?.name ?? "venue da scegliere"}{leg.network ? ` · ${NETWORK_LABELS[leg.network] ?? leg.network}` : ""}</span>
            <span className={`leg leg-${leg.role}`}>{signedQuantity(signed, asset?.symbol ?? "?")}{leg.role === "fee" ? <span className="muted small"> commissione</span> : null}</span></div>;
        })}
        {paidPrice != null ? <div><span className="muted">Prezzo pagato</span><span className="figure">{formatCurrency(paidPrice)}/{assetById.get(mainAsset ?? "")?.symbol}</span></div> : null}
        {kind === "buy" && hint?.price_eur ? <div><span className="muted">Prezzo del giorno ({hint.date.split("-").reverse().join("/")})</span>
          <span className={`figure ${gap != null && Math.abs(gap) > 0.05 ? "warn" : "ok"}`}>{formatCurrency(hint.price_eur)}{gap != null ? ` · scarto ${formatNumber(Math.abs(gap) * 100, 1)} %` : ""}</span></div> : null}
        {kind === "transfer" && rows.find((row) => row.role === "fee")?.quantity ? <div><span className="muted">Commissione</span><span>resta nel costo dell'asset</span></div> : null}
        {kind === "fee" ? <div><span className="muted">Costo</span><span>resta sull'asset che rimane</span></div> : null}
      </div> : null}

      {EXCLUDABLE.includes(kind) || kind === "spend" ? <div className="form-sect">
        <div className="sect-label">Trattamento fiscale</div>
        {EXCLUDABLE.includes(kind) ? <Switch checked={excluded} onChange={setExcluded}><span className="switch-text">
          Escludi dalla tassazione<span className="sub">{kind === "reward"
            ? "Il fatto resta nel registro: niente reddito, e il token resta a costo zero (alla vendita tutto il ricavato è plusvalenza)."
            : "Il fatto resta nel registro: niente plusvalenza né minusvalenza, e il costo degli strati consumati esce con la quantità. Per una cessione in perdita si rinuncia alla minusvalenza."}</span></span></Switch> : null}
        {excluded && EXCLUDABLE.includes(kind) ? <label className="field-stack compact-field"><span>Motivo dell&apos;esclusione</span>
          <input aria-label="Motivo dell'esclusione" value={exclusionReason} maxLength={1000} placeholder="obbligatorio: resta nel registro" onChange={(event) => setExclusionReason(event.target.value)} />
        </label> : null}
        {kind === "spend" ? <Switch checked={asLoss === true} onChange={setAsLoss}><span className="switch-text">
          Vale come minusvalenza<span className="sub">Spento: la quantità esce con il suo costo, che si elenca a parte. Acceso: è una cessione a corrispettivo zero, con la sua minusvalenza.{asLoss == null ? " Ancora da decidere." : ""}</span></span></Switch> : null}
      </div> : null}
      {error ? <div className="error-banner">{error}</div> : null}
    </form>
  </SidePanel>;
}

function removable(kind: OperationKind, rows: Row[], row: Row): boolean {
  if (row.role === "fee") return true;
  const sameRole = rows.filter((item) => item.role === row.role).length;
  if (kind === "swap" || kind === "opening") return sameRole > 1;
  return false;
}

function TransferFields({ rows, direction, assets, updateRow, problem }: {
  rows: Row[];
  direction: "internal" | "deposit" | "withdrawal";
  assets: OperationOptions["assets"];
  updateRow: (key: number, patch: Partial<Row>) => void;
  problem: string | null;
}) {
  const out = rows.find((row) => row.role === "out");
  const inn = rows.find((row) => row.role === "in");
  const fee = rows.find((row) => row.role === "fee");
  const main = direction === "deposit" ? inn : out;
  const asset = main?.asset_id ?? "";
  const setAsset = (value: string) => { for (const row of rows) updateRow(row.key, { asset_id: value }); };
  return <>
    <div className="op-f3">
      <label className="field-stack compact-field"><span>Asset</span>
        <select value={asset} onChange={(event) => setAsset(event.target.value)}>
          <option value="">Scegli…</option>
          {[...assets].sort((a, b) => a.symbol.localeCompare(b.symbol)).map((item) => <option key={item.id} value={item.id}>{item.symbol} · {item.name}</option>)}
        </select>
      </label>
      {direction === "deposit" ? <label className="field-stack compact-field"><span>Arrivato</span>
        <input className="mono" inputMode="decimal" value={inn?.quantity ?? ""} onChange={(event) => inn && updateRow(inn.key, { quantity: event.target.value })} />
      </label> : <label className="field-stack compact-field"><span>Inviato</span>
        <input className="mono" inputMode="decimal" value={out?.quantity ?? ""} onChange={(event) => out && updateRow(out.key, { quantity: event.target.value })} />
        <small className="field-hint">senza la commissione</small>
      </label>}
      <label className="field-stack compact-field"><span>Commissione</span>
        <input className="mono" inputMode="decimal" value={fee?.quantity ?? ""} placeholder="facoltativa" onChange={(event) => fee && updateRow(fee.key, { quantity: event.target.value })} />
        <small className="field-hint">trattenuta da chi invia</small>
      </label>
    </div>
    {direction === "internal" ? <div className="op-f2">
      <label className={`field-stack compact-field${problem ? " err-field" : ""}`}><span>Ricevuto</span>
        <input className={`mono${problem ? " err" : ""}`} inputMode="decimal" value={inn?.quantity ?? ""} placeholder={out?.quantity || ""}
          onChange={(event) => inn && updateRow(inn.key, { quantity: event.target.value })} />
        <small className={problem ? "field-error" : "field-hint"}>{problem ?? "vuoto: quanto è partito"}</small>
      </label>
      <span />
    </div> : null}
  </>;
}

interface Initial {
  kind: OperationKind; subtype: string; at: string; note: string; reason: string;
  venue: string; network: string; toVenue: string; toNetwork: string; rows: Row[]; perRowVenue: boolean;
  value: string; valuation: Valuation | "manual"; relevance: "auto" | "yes" | "no"; relevanceNote: string;
  declared: boolean; adjustmentCost: "keep" | "exits"; direction: "internal" | "deposit" | "withdrawal"; spendReason: string;
  asLoss: boolean | null; exclusion: string | null;
}

function buildInitial(seed: OperationSeed | null | undefined, euro: string, firstVenue: string): Initial {
  const base: Initial = {
    kind: "buy", subtype: "", at: nowRomeInput(), note: "", reason: "", venue: firstVenue, network: "", toVenue: "", toNetwork: "",
    rows: defaultRows("buy", euro), perRowVenue: false, value: "", valuation: "daily_close", relevance: "auto", relevanceNote: "",
    declared: true, adjustmentCost: "keep", direction: "internal", spendReason: "Truffa", asLoss: null, exclusion: null,
  };
  if (!seed) return base;
  const kind = seed.kind;
  const legs = seed.legs;
  const out = legs.find((leg) => leg.role !== "in");
  const inn = legs.find((leg) => leg.role === "in");
  const venuesUsed = new Set(legs.map((leg) => leg.venue_id));
  const result: Initial = {
    ...base,
    kind,
    subtype: seed.subtype ?? (kind === "reward" ? "staking" : ""),
    at: seed.at ? toRomeInput(seed.at) : base.at,
    note: seed.note ?? "",
    reason: seed.reason ?? "",
    value: seed.eur_value != null && seed.eur_value_source !== "daily_close" && seed.eur_value_source !== "month_average" && kind !== "buy"
      ? String(seed.eur_value).replace(".", ",") : "",
    valuation: seed.valuation ?? (kind === "reward" && seed.eur_value != null && seed.eur_value_source === "manual" ? "manual" : "daily_close"),
    relevance: seed.relevance ?? "auto",
    relevanceNote: seed.relevance_note ?? "",
    declared: seed.declared !== false,
    adjustmentCost: seed.adjustment_cost ?? "keep",
    asLoss: seed.as_loss ?? null,
    exclusion: seed.tax_exclusion ? seed.tax_exclusion.reason : null,
    rows: [],
  };
  if (kind === "spend" && seed.reason) {
    const match = SPEND_REASONS.find((item) => seed.reason!.startsWith(`${item}: `) || seed.reason === item);
    if (match) { result.spendReason = match; result.reason = seed.reason.slice(match.length).replace(/^:\s*/, ""); }
  }
  if (kind === "transfer") {
    result.direction = seed.subtype === "deposit" ? "deposit" : seed.subtype === "withdrawal" ? "withdrawal" : "internal";
    const from = result.direction === "deposit" ? inn : out;
    result.venue = from?.venue_id ?? firstVenue;
    result.network = from?.network ?? "";
    result.toVenue = result.direction === "internal" ? inn?.venue_id ?? "" : "";
    result.toNetwork = result.direction === "internal" ? inn?.network ?? "" : "";
    const asset = (out ?? inn)?.asset_id ?? "";
    const pick = (role: LegRole) => legs.find((leg) => leg.role === role);
    result.rows = (["out", "in", "fee"] as LegRole[]).map((role) => newRow(role, { asset_id: asset, quantity: plain(pick(role)?.quantity ?? "") }));
    return result;
  }
  result.perRowVenue = venuesUsed.size > 1;
  const first = legs[0];
  result.venue = first?.venue_id ?? firstVenue;
  result.network = first?.network ?? "";
  if (!result.perRowVenue && legs.some((leg) => (leg.network ?? "") !== (first?.network ?? ""))) result.perRowVenue = true;
  result.rows = legs.length
    ? legs.map((leg) => newRow(leg.role, {
      asset_id: leg.asset_id, quantity: kind === "adjustment" && seed.subtype === "cost" ? "" : plain(leg.quantity), cost: kind === "adjustment" && seed.subtype === "cost" ? "" : leg.cost_eur ?? "", venue_id: leg.venue_id, network: leg.network ?? ""
    }))
    : defaultRows(kind, euro);
  return result;
}

/** Una differenza in euro come testo decimale col segno, otto cifre al massimo. */
function deltaText(value: number): string {
  return value.toFixed(8).replace(/\.?0+$/, "");
}

/** Una data in un anno chiuso: il dichiarato non cambia, il ricalcolo sì (giro C8). */
function ClosedYearNotice({ years, origins, impact, ready, confirmed, onConfirm }: {
  years: number[];
  origins: Map<number, string>;
  impact: TaxImpact | null;
  /** Il modulo è completo: l'anteprima si può chiedere. */
  ready: boolean;
  confirmed: boolean;
  onConfirm: (value: boolean) => void;
}) {
  const label = years.join(" e il ");
  const what = years.map((year) => `il ${year} è ${origins.get(year) === "app" ? "chiuso" : "dichiarato (dall'Excel)"}`).join(", ");
  const changes = impact?.years.flatMap((year) => [
    ...(year.income_count.before !== year.income_count.after
      ? [{ key: `${year.year}-count`, label: `Proventi ${year.year}, accrediti`, before: String(year.income_count.before), after: String(year.income_count.after) }] : []),
    ...year.changes.map((change) => ({
      key: `${year.year}-${change.label}`,
      label: `${change.label} (${year.year})`,
      before: change.before == null ? "—" : formatCurrency(change.before),
      after: change.after == null ? "—" : formatCurrency(change.after),
    })),
  ]) ?? [];
  return <div className="form-sect op-closed-year">
    <div className="note-box"><Icon name="lock" size={15} /><span><b>{what.charAt(0).toUpperCase() + what.slice(1)}.</b> I suoi numeri dichiarati non cambiano; cambiano gli strati di oggi e il ricalcolo, che li mostra accanto.</span></div>
    <div className="recap">
      <div className="recap-title">Cosa cambia nel ricalcolo del {label}</div>
      {!ready ? <div><span className="muted small">Completa venue, asset e quantità per vedere cosa cambia.</span></div>
        : impact == null ? <div><span className="muted small">Calcolo…</span></div>
        : changes.length ? changes.map((change) => <div key={change.key}><span>{change.label}</span>
          <span className="figure"><span className="diff-old">{change.before}</span> <span className="diff-new">{change.after}</span></span></div>)
          : <div><span className="muted small">Nessun numero dell&apos;anno cambia: cambiano solo gli strati.</span></div>}
    </div>
    <Switch checked={confirmed} onChange={onConfirm}><span className="switch-text">Salvo nel {label}: lo so che è chiuso</span></Switch>
  </div>;
}
