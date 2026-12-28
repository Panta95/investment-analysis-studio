import { FormEvent, useState } from "react";

import { createAccount, createTransfer } from "../../api/accounts";
import { GuideHelp } from "../../guide/GuideHelp";
import SidePanel, { PanelFormActions } from "../../components/ui/SidePanel";
import TextField from "../../components/TextField";
import { todayIsoDate } from "../../lib/dates";
import { errorMessage, formatCurrency, formatNumber, numberOrDefault } from "../../lib/format";
import type { AccountSummary } from "../../types/wealth";

const CURRENCIES = ["EUR", "USD", "CHF", "GBP"];

/** Nuovo conto: nome, valuta, saldo iniziale, descrizione. Interessi e
 *  commissioni si impostano dopo, nelle Impostazioni del conto. Con `parent`
 *  è una sezione in valuta di quel conto: una valuta che il conto non ha. */
export function NewAccountPanel({ parent, taken = [], onClose, onCreated }: {
  parent?: AccountSummary;
  /** Le valute che il conto principale ha già, sue o delle sezioni. */
  taken?: string[];
  onClose: () => void;
  onCreated: (account: AccountSummary) => void | Promise<void>;
}) {
  const choices = parent ? CURRENCIES.filter((code) => !taken.includes(code)) : CURRENCIES;
  const [currency, setCurrency] = useState(() => parent ? choices[0] ?? "" : "EUR");
  const [name, setName] = useState(() => parent ? `${parent.name} · ${choices[0] ?? ""}` : "");
  const [openingBalance, setOpeningBalance] = useState("0");
  const [description, setDescription] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) { setError("Inserisci un nome per il conto."); return; }
    setSaving(true);
    setError("");
    try {
      const created = await createAccount({
        name: name.trim(),
        currency,
        parent_account_id: parent?.id ?? null,
        description: description.trim() || null,
        opening_balance: numberOrDefault(openingBalance, 0, Number.NEGATIVE_INFINITY)
      });
      await onCreated(created);
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setSaving(false);
    }
  }

  return <SidePanel title={parent ? "Nuova sezione in valuta" : "Nuovo conto"} onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit}>
      {parent ? <p className="small muted">La parte in valuta del conto {parent.name}, come il multivaluta dell’intermediario: ha saldo e movimenti suoi, nella sua valuta. Le operazioni regolate in {currency || "valuta"} dei portafogli collegati a {parent.name} si registrano qui. <GuideHelp topic="conto-multivaluta" /></p> : null}
      <div className="form-grid">
        <TextField label="Nome" value={name} onChange={setName} placeholder="Es. Conto BancoPosta" />
        <label className="field-stack compact-field">
          <span>Valuta</span>
          <select value={currency} onChange={(event) => {
            const next = event.target.value;
            if (parent && name === `${parent.name} · ${currency}`) setName(`${parent.name} · ${next}`);
            setCurrency(next);
          }}>
            {choices.map((code) => <option key={code} value={code}>{code}</option>)}
          </select>
        </label>
        <div className="field-stack compact-field">
          <TextField label="Saldo iniziale" value={openingBalance} type="number" step="0.01" onChange={setOpeningBalance} />
          <small>Il saldo prima del primo movimento che registrerai <GuideHelp topic="saldo-iniziale" /></small>
        </div>
        <TextField label="Descrizione" value={description} onChange={setDescription} placeholder="Facoltativa" />
      </div>
      {parent ? null : <p className="small muted">Interessi e commissioni si impostano dopo, nelle Impostazioni del conto. Collega poi un portafoglio al conto per vederlo fra gli intermediari.</p>}
      {error ? <div className="error-banner">{error}</div> : null}
      <PanelFormActions submit={parent ? "Aggiungi sezione" : "Crea conto"} disabled={saving || !currency} onCancel={onClose} />
    </form>
  </SidePanel>;
}

/** Giroconto: i due movimenti insieme, con il saldo dei due conti dopo. */
export function TransferPanel({ accounts, defaultTo, onClose, onDone }: {
  accounts: AccountSummary[];
  /** Il conto da cui si apre il pannello, proposto come destinazione. */
  defaultTo?: string;
  onClose: () => void;
  onDone: () => void | Promise<void>;
}) {
  const [from, setFrom] = useState(() => accounts.find((account) => account.id !== defaultTo)?.id ?? "");
  const [to, setTo] = useState(defaultTo ?? "");
  const [amount, setAmount] = useState("");
  const [credited, setCredited] = useState("");
  const [date, setDate] = useState(() => todayIsoDate());
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const value = Number(amount);
  const source = accounts.find((account) => account.id === from);
  const target = accounts.find((account) => account.id === to);
  const moved = Number.isFinite(value) && value > 0 ? value : 0;
  /** Fra valute diverse è un cambio: entra il controvalore applicato dalla banca. */
  const exchange = Boolean(source && target && source.currency !== target.currency);
  const creditedValue = Number(credited);
  const received = exchange ? (Number.isFinite(creditedValue) && creditedValue > 0 ? creditedValue : 0) : moved;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!from || !to || !moved) { setError("Per il giroconto scegli i due conti e un importo positivo."); return; }
    if (exchange && !received) { setError(`Indica quanto è entrato in ${target!.currency}: è il cambio applicato dalla banca.`); return; }
    setSaving(true);
    setError("");
    try {
      await createTransfer({ from_account_id: from, to_account_id: to, movement_date: date, amount: moved, ...(exchange ? { target_amount: received } : {}) });
      await onDone();
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setSaving(false);
    }
  }

  const options = accounts.map((account) => <option key={account.id} value={account.id}>
    {account.name} · {formatCurrency(account.balance, account.currency)}
  </option>);
  return <SidePanel title="Giroconto" onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit}>
      <label className="field-stack compact-field">
        <span>Da</span>
        <select value={from} onChange={(event) => setFrom(event.target.value)}>
          <option value="">Seleziona conto…</option>{options}
        </select>
      </label>
      <label className="field-stack compact-field">
        <span>A</span>
        <select value={to} onChange={(event) => setTo(event.target.value)}>
          <option value="">Seleziona conto…</option>{options}
        </select>
      </label>
      <div className="form-grid">
        <TextField label={exchange ? `Importo addebitato (${source!.currency})` : "Importo"} value={amount} type="number" step="0.01" onChange={setAmount} />
        {exchange ? <TextField label={`Importo accreditato (${target!.currency})`} value={credited} type="number" step="0.01" onChange={setCredited} /> : null}
        <TextField label="Data" value={date} type="date" onChange={setDate} />
      </div>
      {exchange && moved && received ? <p className="small muted">Cambio applicato: 1 {source!.currency} = {formatNumber(received / moved, 4)} {target!.currency} (1 {target!.currency} = {formatNumber(moved / received, 4)} {source!.currency}), spread compreso.</p> : null}
      {source || target ? <div className="recap">
        {source ? <div><span className="muted">{source.name} dopo</span><span className="figure">{formatCurrency(source.balance - moved, source.currency)}</span></div> : null}
        {target && target.id !== source?.id ? <div><span className="muted">{target.name} dopo</span><span className="figure">{formatCurrency(target.balance + received, target.currency)}</span></div> : null}
      </div> : null}
      <p className="small muted">{exchange
        ? "Un cambio di valuta: registra i due movimenti insieme, ciascuno nella valuta del suo conto, con gli importi della contabile. Non è un'entrata né un'uscita."
        : "Registra i due movimenti insieme. Non è un'entrata né un'uscita."}</p>
      {error ? <div className="error-banner">{error}</div> : null}
      <PanelFormActions submit="Registra giroconto" disabled={saving} onCancel={onClose} />
    </form>
  </SidePanel>;
}
