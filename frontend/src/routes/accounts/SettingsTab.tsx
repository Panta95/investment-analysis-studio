import { useEffect, useState, type ReactNode } from "react";

import { updateAccount } from "../../api/accounts";
import TextField from "../../components/TextField";
import { Card } from "../../components/ui/Layout";
import { GuideHelp } from "../../guide/GuideHelp";
import { useHistory, useHistoryDraft } from "../../history/HistoryProvider";
import { errorMessage, formatCurrency, formatPercent } from "../../lib/format";
import type { AccountSummary, InterestFrequency, StampDutyPeriod } from "../../types/wealth";
import { FREQUENCIES, hasFees, tradeCost } from "./model";

interface SettingsForm {
  name: string;
  opening: string;
  description: string;
  rate: string;
  frequency: InterestFrequency | "";
  taxRate: string;
  interestStart: string;
  feeFixed: string;
  feePct: string;
  feeMin: string;
  feeMax: string;
  fractional: boolean;
  stampPeriod: StampDutyPeriod;
  stampFixed: string;
}

const STAMP_PERIODS: { value: StampDutyPeriod; label: string }[] = [
  { value: "none", label: "Non stimare" },
  { value: "quarterly", label: "Trimestrale" },
  { value: "semiannual", label: "Semestrale" },
  { value: "annual", label: "Annuale" }
];

function formOf(account: AccountSummary): SettingsForm {
  return {
    name: account.name,
    opening: String(account.opening_balance),
    description: account.description ?? "",
    rate: account.interest_rate == null ? "" : String(account.interest_rate),
    frequency: account.interest_frequency ?? "",
    taxRate: String(account.interest_tax_rate ?? 26),
    interestStart: account.interest_start_date ?? "",
    feeFixed: String(account.fee_fixed ?? 0),
    feePct: String(account.fee_pct ?? 0),
    feeMin: String(account.fee_min ?? 0),
    feeMax: account.fee_max == null ? "" : String(account.fee_max),
    fractional: account.fractional_shares ?? true,
    stampPeriod: account.stamp_duty_period ?? "none",
    stampFixed: String(account.stamp_duty_fixed ?? 0)
  };
}

const SAMPLES = [500, 2000, 10000];

/**
 * Le impostazioni del conto in tre card (conto, interessi, costo di un
 * eseguito), ciascuna con l'anteprima di ciò che cambia, e una sola barra di
 * salvataggio in fondo. Resta montata anche quando si guarda un'altra scheda:
 * passare ai movimenti non butta la bozza.
 */
export default function SettingsTab({ account, hidden, onSaved, dangerZone }: {
  account: AccountSummary;
  hidden: boolean;
  onSaved: (message: string) => void | Promise<void>;
  dangerZone: ReactNode;
}) {
  const history = useHistory();
  const [form, setForm] = useState<SettingsForm>(() => formOf(account));
  const [baseline, setBaseline] = useState(() => JSON.stringify(formOf(account)));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const dirty = JSON.stringify(form) !== baseline;
  // Un conto riletto (dopo una modifica altrove o un annulla) diventa la nuova
  // base; la bozza in corso resta, se c'è.
  useEffect(() => {
    const next = formOf(account);
    if (JSON.stringify(next) === baseline) return;
    if (!dirty) setForm(next);
    setBaseline(JSON.stringify(next));
  }, [account]);
  useHistoryDraft("account-settings", dirty, async () => { setForm(formOf(account)); });
  const patch = (changes: Partial<SettingsForm>) => setForm((current) => ({ ...current, ...changes }));

  async function save() {
    setSaving(true);
    setError("");
    try {
      await updateAccount(account.id, {
        name: form.name.trim() || undefined,
        description: form.description.trim() || null,
        opening_balance: Number(form.opening) || 0,
        // Vuoto = il conto non rende, ed è il caso normale.
        interest_rate: form.rate.trim() ? Number(form.rate) : null,
        interest_frequency: form.frequency || null,
        interest_tax_rate: Number(form.taxRate) || 0,
        interest_start_date: form.interestStart || null,
        fee_fixed: Number(form.feeFixed) || 0,
        fee_pct: Number(form.feePct) || 0,
        fee_min: Number(form.feeMin) || 0,
        // Vuoto = nessun tetto, che è diverso da un tetto a zero.
        fee_max: form.feeMax.trim() ? Number(form.feeMax) : null,
        fractional_shares: form.fractional,
        stamp_duty_period: form.stampPeriod,
        stamp_duty_fixed: Number(form.stampFixed) || 0
      });
      setBaseline(JSON.stringify(form));
      await onSaved("Impostazioni del conto salvate.");
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setSaving(false);
    }
  }

  const rate = Number(form.rate);
  const yearGross = form.rate.trim() && Number.isFinite(rate) ? Math.max(account.balance, 0) * rate / 100 : null;
  const yearTax = yearGross == null ? null : yearGross * (Number(form.taxRate) || 0) / 100;
  const fees = {
    fee_fixed: Number(form.feeFixed) || 0,
    fee_pct: Number(form.feePct) || 0,
    fee_min: Number(form.feeMin) || 0,
    fee_max: form.feeMax.trim() ? Number(form.feeMax) : null
  };

  return <div className="account-settings" hidden={hidden}>
    {error ? <div className="error-banner">{error}</div> : null}
    <div className="settings-grid">
      <Card title="Conto" aside={<GuideHelp topic="saldo-iniziale" />}>
        <div className="form-grid">
          <TextField label="Nome" value={form.name} onChange={(name) => patch({ name })} />
          <div className="field-stack compact-field">
            <label className="field-stack compact-field"><span>Valuta</span><input value={account.currency} readOnly disabled /></label>
            <small>Si sceglie alla creazione</small>
          </div>
          <div className="field-stack compact-field">
            <TextField label="Saldo iniziale" value={form.opening} type="number" step="0.01" onChange={(opening) => patch({ opening })} />
            <small>Il saldo prima del primo movimento registrato</small>
          </div>
          <TextField label="Descrizione" value={form.description} onChange={(description) => patch({ description })} placeholder="Facoltativa" />
        </div>
      </Card>

      <Card title="Interessi sul conto" aside={<>{form.rate.trim() ? "maturano giorno per giorno" : "il conto non rende"} <GuideHelp topic="interessi-commissioni" /></>}>
        <div className="form-grid">
          <TextField label="Tasso annuo lordo (%)" value={form.rate} type="number" step="0.01" onChange={(value) => patch({ rate: value })} placeholder="vuoto = non rende" />
          <label className="field-stack compact-field">
            <span>Capitalizzazione</span>
            <select value={form.frequency} onChange={(event) => patch({ frequency: event.target.value as InterestFrequency | "" })}>
              <option value="">—</option>
              {FREQUENCIES.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
            </select>
          </label>
          <TextField label="Ritenuta (%)" value={form.taxRate} type="number" step="0.01" onChange={(taxRate) => patch({ taxRate })} />
          <div className="field-stack compact-field">
            <TextField label="Interessi da" value={form.interestStart} type="date" onChange={(interestStart) => patch({ interestStart })} />
            <small>Il punto zero: niente proposte per periodi già incassati</small>
          </div>
        </div>
        <div className="settings-preview">
          {yearGross == null
            ? <p>Senza tasso il conto non rende e non compaiono proposte di interessi. È il caso normale per un conto titoli.</p>
            : <>
              <span>In un anno, sul saldo di oggi ({formatCurrency(account.balance, account.currency)}):</span>
              <div className="settings-preview-rows">
                <div><span className="label">Lordo</span><b className="figure">{formatCurrency(yearGross, account.currency)}</b></div>
                <div><span className="label">Ritenuta</span><b className="figure">{formatCurrency(yearTax, account.currency)}</b></div>
                <div><span className="label">Netto</span><b className="figure">{formatCurrency((yearGross ?? 0) - (yearTax ?? 0), account.currency)}</b></div>
              </div>
            </>}
        </div>
      </Card>

      <Card title="Costo di un eseguito" className="settings-wide" aside={<span className="formula">min(max(% × importo, minimo), massimo) + fissa</span>}>
        <div className="form-grid fee-fields">
          <TextField label="Fissa (€)" value={form.feeFixed} type="number" step="0.01" onChange={(feeFixed) => patch({ feeFixed })} />
          <TextField label="Variabile (%)" value={form.feePct} type="number" step="0.001" onChange={(feePct) => patch({ feePct })} />
          <TextField label="Minimo (€)" value={form.feeMin} type="number" step="0.01" onChange={(feeMin) => patch({ feeMin })} />
          <TextField label="Massimo (€)" value={form.feeMax} type="number" step="0.01" onChange={(feeMax) => patch({ feeMax })} placeholder="vuoto = nessun tetto" />
          <label className="field-stack compact-field">
            <span>Frazioni di quota</span>
            <select value={form.fractional ? "yes" : "no"} onChange={(event) => patch({ fractional: event.target.value === "yes" })}>
              <option value="yes">Ammesse</option>
              <option value="no">Non ammesse</option>
            </select>
          </label>
        </div>
        <div className="settings-preview">
          {hasFees(fees) ? <>
            <span>Un'operazione costerebbe:</span>
            <div className="settings-preview-rows">
              {SAMPLES.map((amount) => {
                const cost = tradeCost(amount, fees);
                return <div key={amount}>
                  <span className="label">su {formatCurrency(amount, "EUR")}</span>
                  <b className="figure">{formatCurrency(cost, "EUR")}</b>
                  <span className="small muted">{formatPercent((cost / amount) * 100, 2)} dell'importo</span>
                </div>;
              })}
            </div>
            <p className="small muted">Con le commissioni dichiarate, i consigli di riallineamento spendono il versamento in strumenti e commissioni, e accorpano gli acquisti troppo piccoli per ripagarle.</p>
          </> : <p>Senza commissioni dichiarate, i consigli di riallineamento e il piano di ingresso ne ignorano il costo: non perché sia gratis, ma perché la app non lo sa.</p>}
        </div>
      </Card>

      {account.parent_account_id ? null : <Card title="Bollo" className="settings-wide" aside={form.stampPeriod === "none" ? "nessuna stima" : "stima nei prossimi addebiti"}>
        <div className="form-grid">
          <label className="field-stack compact-field">
            <span>Addebito del bollo</span>
            <select value={form.stampPeriod} onChange={(event) => patch({ stampPeriod: event.target.value as StampDutyPeriod })}>
              {STAMP_PERIODS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
            </select>
          </label>
          <div className="field-stack compact-field">
            <TextField label="Quota fissa annua del conto (€)" value={form.stampFixed} type="number" step="0.01" onChange={(stampFixed) => patch({ stampFixed })} placeholder="34,20" />
            <small>34,20 € se la giacenza media supera 5.000 €; 0 se non è dovuta</small>
          </div>
        </div>
        <div className="settings-preview">
          {form.stampPeriod === "none"
            ? <p>Senza periodicità il conto non stima il bollo. Le imposte calcolate dallo zainetto compaiono comunque tra i prossimi addebiti.</p>
            : <p>Nei prossimi addebiti compare il bollo del periodo in corso: 0,20% annuo del valore dei portafogli collegati, più la quota fissa del conto, in proporzione ai giorni. È una stima: il bollo vero lo registri quando arriva, e una volta registrato quello del periodo chiuso sparisce dalla lista.</p>}
        </div>
      </Card>}

      {dangerZone}
    </div>

    {dirty ? <div className="draft-bar" role="region" aria-label="Modifiche non salvate">
      <span>Modifiche non salvate alle impostazioni del conto</span>
      <div className="draft-bar-actions">
        <button type="button" className="button" disabled={saving} onClick={() => setForm(formOf(account))}>Annulla modifiche</button>
        <button type="button" className="button button-primary" disabled={saving || history.busy || history.stale} onClick={() => void save()}>Salva impostazioni</button>
      </div>
    </div> : null}
  </div>;
}
