import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { getInstrumentTax, listTaxWallets, saveInstrumentTax } from "../../api/tax";
import Icon from "../../components/ui/Icon";
import { Card } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import { useHistoryDraft, useHistoryVersion } from "../../history/HistoryProvider";
import { errorMessage, formatCurrency, formatNumber, formatPercent } from "../../lib/format";
import { taxNumber, taxToday } from "../../lib/tax";
import { parseDecimal } from "../../lib/transactionEntry";
import type { CardPosition, InstrumentCardDetail } from "../../types/instrument";
import type { InstrumentTaxProfile, TaxPeriod, TaxWallet } from "../../types/tax";

const FULL_RATE = 26;
const STATE_RATE = 12.5;

/** L'aliquota di un periodo: quella scritta, oppure la media pesata con la quota di titoli di Stato. */
function periodRate(period: TaxPeriod) {
  if (period.rate_mode === "government_share") {
    const share = parseDecimal(String(period.government_share));
    return Number.isFinite(share) ? FULL_RATE - (FULL_RATE - STATE_RATE) * share / 100 : null;
  }
  const rate = parseDecimal(String(period.rate));
  return Number.isFinite(rate) ? rate : null;
}

/** Il periodo che vale oggi, o l'ultimo se nessuno copre oggi. */
function currentPeriod(periods: TaxPeriod[]) {
  const today = taxToday();
  return periods.find((period) => period.start <= today && (!period.end || period.end >= today)) ?? periods.at(-1) ?? null;
}

/**
 * La fiscalità di uno strumento, personale: trattamento in tre campi, aliquote
 * nel tempo in tabella e "Che effetto ha" con esempi che seguono l'aliquota
 * inserita. Le modifiche stanno in una bozza con la barra in basso.
 */
export default function TaxTab({ card, position }: { card: InstrumentCardDetail; position: CardPosition | null }) {
  const cardId = card.id;
  const [saved, setSaved] = useState<InstrumentTaxProfile>();
  const [draft, setDraft] = useState<InstrumentTaxProfile>();
  const [wallets, setWallets] = useState<TaxWallet[]>([]);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const history = useHistoryVersion();
  const changed = JSON.stringify(saved) !== JSON.stringify(draft);
  useHistoryDraft(`tax-profile-${cardId}`, changed, async () => {
    const value = await getInstrumentTax(cardId);
    setSaved(value); setDraft((old) => old ? { ...old, revision: value.revision } : value);
  });
  useEffect(() => {
    let live = true;
    getInstrumentTax(cardId).then((value) => {
      if (!live) return;
      setSaved(value);
      setDraft((old) => old && JSON.stringify(old) !== JSON.stringify(saved) ? old : value);
    }).catch((reason) => { if (live) setError(errorMessage(reason)); });
    listTaxWallets().then((value) => { if (live) setWallets(value); }).catch(() => undefined);
    return () => { live = false; };
  }, [cardId, history]);

  function patch(value: Partial<InstrumentTaxProfile>) { setDraft((old) => old && ({ ...old, ...value })); setMessage(""); }
  function period(index: number, value: Partial<TaxPeriod>) {
    if (draft) patch({ periods: draft.periods.map((item, i) => i === index ? { ...item, ...value } : item) });
  }
  function add() {
    if (!draft) return;
    const day = taxToday(); const year = day.slice(0, 4); const second = Number(day.slice(5, 7)) > 6;
    const start = `${year}-${second ? "07" : "01"}-01`;
    const previous = new Date(`${start}T12:00:00Z`); previous.setUTCDate(previous.getUTCDate() - 1);
    const last = draft.periods.at(-1)!;
    patch({ periods: [...draft.periods.map((item) => !item.end && item.start < start ? { ...item, end: previous.toISOString().slice(0, 10) } : item),
      { ...last, start, end: draft.mode === "variable" ? `${year}-${second ? "12-31" : "06-30"}` : null }] });
  }
  async function save() {
    if (!draft) return; setBusy(true); setError("");
    try {
      const value = await saveInstrumentTax(cardId, { ...draft, periods: draft.periods.map((item) => ({ ...item,
        rate: taxNumber(String(item.rate), "Aliquota")!, government_share: taxNumber(String(item.government_share), "Quota agevolata")! })) });
      setSaved(value); setDraft(value); setMessage("Profilo salvato. Fiscalità e addebiti automatici aggiornati.");
    } catch (reason) { setError(errorMessage(reason)); } finally { setBusy(false); }
  }

  if (!draft) return <div className="instrument-tax"><p className="empty-state" role="status">Caricamento del profilo fiscale…</p>
    {error ? <div className="error-banner" role="alert">{error}</div> : null}</div>;

  const traded = new Set((position?.portfolios ?? []).map((item) => item.portfolio_id));
  const using = wallets.filter((wallet) => wallet.portfolio_ids.some((id) => traded.has(id)));
  const pending = changed || draft.suggested || draft.conflicts.length > 0;
  const state = draft.conflicts.length ? <Pill tone="estimate">da riconciliare</Pill>
    : draft.suggested ? <Pill tone="estimate">suggerito</Pill> : <Pill tone="measured">confermato</Pill>;

  return <div className="instrument-tax" aria-label="Profilo fiscale dello strumento" role="region">
    {error ? <div className="error-banner" role="alert">{error}</div> : null}
    {message ? <div className="status-banner" role="status">{message}</div> : null}
    {draft.conflicts.length ? <p role="alert" className="warning-banner">I vecchi zainetti hanno profili discordanti. Scegli il trattamento corretto e salva per riconciliarli.</p> : null}
    <fieldset disabled={busy} className="plain-fieldset">
      <Card title="Trattamento fiscale" aside={state}>
        <p className="card-lead">Personale: vale per tutti i tuoi portafogli e per tutti i listing dello stesso ISIN. Ogni operazione usa
          il periodo della sua data fiscale.</p>
        <div className="form-grid form-grid-3">
          <label className="field-stack compact-field"><span>Guadagni e perdite</span>
            <select aria-label="Guadagni e perdite" value={draft.kind} onChange={(event) => patch({ kind: event.target.value as InstrumentTaxProfile["kind"] })}>
              <option value="diverse">Redditi diversi: guadagni compensabili</option>
              <option value="fund">ETF o fondo: utili non compensabili, perdite compensabili</option>
              <option value="unsupported">Da classificare</option>
            </select></label>
          <label className="field-stack compact-field"><span>Cedole e dividendi</span>
            <select aria-label="Cedole e dividendi" value={draft.income_kind} onChange={(event) => patch({ income_kind: event.target.value as InstrumentTaxProfile["income_kind"] })}>
              <option value="capital">Redditi di capitale: non compensabili</option>
              <option value="diverse">Redditi diversi: compensabili</option>
              <option value="unsupported">Da classificare</option>
            </select>
            {card.instrument_type === "certificate" ? <small>Di regola i premi dei certificati sono redditi diversi; se il certificato protegge il 100% del capitale sono redditi di capitale.</small> : null}</label>
          <label className="field-stack compact-field"><span>Tassazione</span>
            <select aria-label="Tassazione" value={draft.mode} onChange={(event) => patch({ mode: event.target.value as "fixed" | "variable" })}>
              <option value="fixed">Fissa</option>
              <option value="variable">Variabile nel tempo</option>
            </select></label>
        </div>
        <p className="chart-note">{using.length ? <>Lo usano gli zainetti: {using.map((wallet, index) => <span key={wallet.id}>
          {index ? ", " : ""}<Link to={`/tax?wallet=${wallet.id}`}>{wallet.name}</Link></span>)}.</>
          : "Nessuno dei tuoi zainetti lo contiene ancora."}</p>
      </Card>

      <div className="grid-2">
        <Card title="Aliquote nel tempo" aside={<button type="button" className="button button-small" onClick={add}><Icon name="plus" />Aggiungi periodo</button>}>
          <table className="data-table tax-periods">
            <thead><tr><th>Dal</th><th>Al</th><th>Valore</th><th className="num">Aliquota</th><th /></tr></thead>
            <tbody>{draft.periods.map((item, index) => <tr key={index}>
              <td><input aria-label={`Inizio periodo ${index + 1}`} type="date" value={item.start} onChange={(event) => period(index, { start: event.target.value })} /></td>
              <td><input aria-label={`Fine periodo ${index + 1}`} type="date" value={item.end ?? ""} onChange={(event) => period(index, { end: event.target.value || null })} />
                {!item.end ? <span className="sub">senza termine</span> : null}</td>
              <td><select aria-label={`Valore del periodo ${index + 1}`} value={item.rate_mode}
                onChange={(event) => period(index, { rate_mode: event.target.value as TaxPeriod["rate_mode"], government_share: 0, rate: FULL_RATE })}>
                <option value="effective">Aliquota effettiva</option>
                {draft.kind === "fund" ? <option value="government_share">Quota agevolata al 12,5 %</option> : null}
              </select></td>
              <td className="num"><span className="rate-input">
                {item.rate_mode === "effective"
                  ? <input aria-label="Aliquota effettiva (%)" inputMode="decimal" value={String(item.rate)}
                    onChange={(event) => period(index, { rate: event.target.value, government_share: 0 })} />
                  : <input aria-label="Quota agevolata (%)" inputMode="decimal" value={String(item.government_share)}
                    onChange={(event) => period(index, { government_share: event.target.value, rate: FULL_RATE })} />} %</span></td>
              <td className="num">{draft.periods.length > 1 ? <button type="button" className="icon-button" aria-label={`Rimuovi periodo ${index + 1}`}
                title="Rimuovi periodo" onClick={() => patch({ periods: draft.periods.filter((_, other) => other !== index) })}><Icon name="close" /></button> : null}</td>
            </tr>)}</tbody>
          </table>
          <p className="chart-note">Una nuova decorrenza conserva le aliquote di prima. Correggere un periodo passato ricalcola quel periodo
            e quelli dopo; le rettifiche a mano degli addebiti restano.
            {draft.mode === "variable" ? " Se manca il periodo nuovo vale l'ultimo valore, con un avviso: un'aliquota futura non si applica mai al passato." : ""}
            {draft.kind === "fund" ? " Per un fondo con titoli di Stato si può inserire la quota agevolata al 12,5 % al posto dell'aliquota." : ""}</p>
        </Card>
        <Card title="Che effetto ha" aside={<span>esempi con l'aliquota inserita</span>}>
          <TaxEffect card={card} profile={draft} />
        </Card>
      </div>
    </fieldset>

    {pending ? <div className="draft-bar" role="region" aria-label="Modifiche non salvate">
      <span>{changed ? "Profilo fiscale non salvato. Zainetti e addebiti usano ancora quello salvato."
        : "Profilo suggerito dalla categoria: controlla trattamento e aliquote, poi salvalo."}</span>
      <div className="draft-bar-actions">
        {changed ? <button type="button" className="button" disabled={busy} onClick={() => {
          void getInstrumentTax(cardId).then((value) => { setSaved(value); setDraft(value); setError(""); }).catch((reason) => setError(errorMessage(reason)));
        }}>Scarta</button> : null}
        <button type="button" className="button button-primary" disabled={busy} onClick={() => void save()}>Salva profilo fiscale</button>
      </div>
    </div> : null}
  </div>;
}

/** Tre esempi con l'aliquota del periodo di oggi: guadagno, perdita, cedola o dividendo. */
function TaxEffect({ card, profile }: { card: InstrumentCardDetail; profile: InstrumentTaxProfile }) {
  const current = currentPeriod(profile.periods);
  const rate = current ? periodRate(current) : null;
  if (rate == null) return <p className="empty-state">Inserisci un'aliquota valida per vedere l'effetto.</p>;
  const bond = card.instrument_type === "bond";
  const fund = profile.kind === "fund";
  const expiry = Number(taxToday().slice(0, 4)) + 4;
  const income = bond ? 110 : 100;
  const accumulates = /acc/i.test(card.distribution_policy ?? "");
  const offset = rate < FULL_RATE ? 1000 * rate / FULL_RATE : null;
  const gain = profile.kind === "unsupported" ? "Da classificare: la app non calcola l'imposta e lo segnala nella Fiscalità."
    : fund ? "Per un fondo il guadagno è reddito di capitale: non usa le minus dello zainetto."
      : offset != null ? `Con le minus disponibili ne compensa ${formatCurrency(offset)} (il ${formatPercent(rate / FULL_RATE * 100, 2)}, perché l'aliquota è ${formatPercent(rate, 1)} invece del 26 %).`
        : "Si compensa con le minus disponibili.";
  return <dl className="tax-effect">
    <div><dt className="label">Vendi con 1.000 € di guadagno</dt>
      <dd><b className="figure">{profile.kind === "unsupported" ? "—" : formatCurrency(1000 * rate / 100)}</b> di imposta. {gain}</dd></div>
    <div><dt className="label">Vendi con 1.000 € di perdita</dt>
      <dd>{profile.kind === "unsupported" ? "Da classificare: la minus non si registra da sola."
        : <><b className="figure">{formatCurrency(1000)}</b> di minus nello zainetto, da usare entro il 31/12/{expiry}.</>}</dd></div>
    <div><dt className="label">{bond ? `Incassi una cedola di ${formatNumber(income, 0)} €` : `Se distribuisse ${formatNumber(income, 0)} € di dividendi`}</dt>
      <dd>{profile.income_kind === "unsupported" ? "Da classificare: la ritenuta non si calcola."
        : <><b className="figure">{formatCurrency(income * rate / 100)}</b> di ritenuta, {profile.income_kind === "capital"
          ? "reddito di capitale: non tocca le minus." : "reddito diverso: si compensa con le minus."}</>}
        {!bond && accumulates ? ` ${card.canonical_symbol || "Questo fondo"} accumula, quindi oggi non succede.` : ""}</dd></div>
  </dl>;
}
