import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import {
  addCryptoAddress, createCryptoVenue, deleteCryptoAddress, deleteCryptoVenue, getCosmosSiblings, getCryptoReconcile, linkCryptoAddress,
  listCryptoAssets, listCryptoVenues, readCryptoBalances, removeCryptoContainerFrom, replaceCryptoKey, saveCryptoBalances,
  setCryptoContainerFrom, updateCryptoAddress, updateCryptoVenue
} from "../../api/crypto";
import { useAuth } from "../../auth/AuthContext";
import { useConfirm } from "../../components/ConfirmDialog";
import PageSkeleton from "../../components/PageSkeleton";
import SegmentedControl from "../../components/SegmentedControl";
import Icon from "../../components/ui/Icon";
import { Card, PageHead } from "../../components/ui/Layout";
import { MoreMenu } from "../../components/ui/Menu";
import { Pill } from "../../components/ui/Pill";
import SidePanel, { PanelFormActions } from "../../components/ui/SidePanel";
import Switch from "../../components/ui/Switch";
import WarnStrip from "../../components/ui/WarnStrip";
import { NOT_APPLICABLE, errorMessage, formatCurrency, formatDate, formatDateTime, formatInteger } from "../../lib/format";
import type {
  AccountType, AddressInput, BalanceInput, BitcoinReadDetail, Compartment, CosmosSiblings, CryptoAddress, CryptoAsset, CryptoVenue, Custody,
  EvmNetworkId, ExchangeId, ExchangeKey, Family, ReadReport, ReconcileRow
} from "../../types/crypto";
import {
  ACCOUNT_LABELS, ACCOUNT_TYPE_LABELS, AssetBadge, COMPARTMENT_LABELS, CUSTODY_LABELS, EVM_NETWORKS, EXCHANGE_HINTS, EXCHANGE_LABELS,
  FAMILY_LABELS, MANUAL_COMPARTMENTS, NETWORK_LABELS, cosmosChainOf, formatBlock, formatQuantity, satoshiToBtc, shortAddress
} from "./common";
import { signedQuantity } from "./operations";

interface DraftRow extends BalanceInput { key: number }

/** La quantità esatta nel campo, con la virgola: nessuna cifra si perde salvando. */
function toInput(quantity: string): string {
  return quantity.replace(".", ",");
}

function familyOf(venue: CryptoVenue): Family | null {
  return venue.addresses[0]?.family ?? null;
}

/** Le letture di un wallet, tutte: per indirizzo e per rete. */
function readsOf(venue: CryptoVenue) {
  return venue.addresses.flatMap((address) => (address.reads ?? []).map((read) => ({ address, read })));
}

/** «letto l'11/11 alle 07:30», «lettura fallita», «dichiarato il 28/10». */
function venueSource(venue: CryptoVenue): { tone: "read" | "manual" | "error"; text: string } {
  if (venue.kind === "exchange") {
    const credential = venue.credential;
    if (!credential || credential.status === "never") return { tone: "error", text: "mai letto" };
    if (credential.status === "error") return { tone: "error", text: "lettura fallita" };
    return { tone: "read", text: credential.ok_at ? `letto il ${formatDateTime(credential.ok_at)}` : "letto" };
  }
  if (venue.kind !== "wallet") {
    return { tone: "manual", text: venue.balances_day ? `dichiarato il ${formatDate(venue.balances_day).slice(0, 5)}` : "nessun saldo" };
  }
  const reads = readsOf(venue).map((item) => item.read);
  if (!reads.length) return { tone: "error", text: "mai letto" };
  if (reads.some((read) => read.status === "error")) return { tone: "error", text: "lettura fallita" };
  const last = reads.map((read) => read.ok_at ?? "").sort().at(-1);
  return { tone: "read", text: last ? `letto il ${formatDateTime(last)}` : "letto" };
}

function readSummary(report: ReadReport, name: string): string {
  if (!report.reads.length) return `${name}: niente da leggere.`;
  if (!report.failed) return `${name}: ${report.ok === 1 ? "saldo letto" : `${report.ok} letture riuscite`}.`;
  return `${name}: ${report.failed} ${report.failed === 1 ? "lettura fallita" : "letture fallite"} su ${report.reads.length}. Resta il saldo dell'ultima lettura riuscita.`;
}

export default function CryptoVenuesPage() {
  const { canDelete } = useAuth();
  const confirm = useConfirm();
  const [params, setParams] = useSearchParams();
  const [venues, setVenues] = useState<CryptoVenue[] | null>(null);
  const [custody, setCustody] = useState<Record<Custody, number>>({ self: 0, platform: 0 });
  const [assets, setAssets] = useState<CryptoAsset[]>([]);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [panel, setPanel] = useState<"create" | "edit" | "address" | "key" | "link" | null>(null);
  const [editAddress, setEditAddress] = useState<CryptoAddress | null>(null);
  const [reading, setReading] = useState<string | null>(null);
  const sequence = useRef(0);
  const selectedId = params.get("venue");

  const load = useCallback(async () => {
    const ticket = ++sequence.current;
    try {
      const [payload, registry] = await Promise.all([listCryptoVenues(), listCryptoAssets()]);
      if (ticket !== sequence.current) return;
      setVenues(payload.results);
      setCustody(payload.custody);
      setAssets(registry.results);
      setError("");
    } catch (currentError) {
      if (ticket === sequence.current) setError(errorMessage(currentError));
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const selected = useMemo(() => {
    if (!venues?.length) return null;
    return venues.find((venue) => venue.id === selectedId) ?? venues.find((venue) => !venue.archived) ?? venues[0];
  }, [venues, selectedId]);

  function select(id: string) {
    const next = new URLSearchParams(params);
    next.set("venue", id);
    setParams(next, { replace: true });
    setMessage("");
  }

  async function read(venue: Pick<CryptoVenue, "id" | "name" | "kind">) {
    setReading(venue.id);
    setError("");
    setMessage(venue.kind === "exchange" ? `Lettura di ${venue.name} in corso.` : `Lettura di ${venue.name} in corso: un conto Bitcoin può chiedere fino a un minuto.`);
    try {
      const report = await readCryptoBalances(venue.id);
      setMessage(readSummary(report, venue.name));
      await load();
    } catch (currentError) {
      setMessage("");
      setError(errorMessage(currentError));
    } finally {
      setReading(null);
    }
  }

  /** Dopo un collegamento: legge le venue appena diventate wallet, una alla volta. */
  async function readLinked(linked: { id: string; name: string }[]) {
    const lines: string[] = [];
    setError("");
    try {
      for (const venue of linked) {
        setReading(venue.id);
        setMessage(`Lettura di ${venue.name} in corso.`);
        lines.push(readSummary(await readCryptoBalances(venue.id), venue.name));
      }
      setMessage(lines.join(" "));
    } catch (currentError) {
      setMessage(lines.join(" "));
      setError(errorMessage(currentError));
    } finally {
      setReading(null);
      await load();
    }
  }

  async function remove(venue: CryptoVenue) {
    const ok = await confirm({
      title: "Elimina venue",
      message: `Eliminare ${venue.name} con tutti i suoi saldi, anche quelli dei giorni passati? Per toglierla dal valore senza perdere la storia usa «Archivia».`,
      confirmLabel: "Elimina", danger: true
    });
    if (!ok) return;
    try {
      await deleteCryptoVenue(venue.id);
      setMessage(`${venue.name} eliminata.`);
      await load();
    } catch (currentError) { setError(errorMessage(currentError)); }
  }

  async function archive(venue: CryptoVenue) {
    try {
      await updateCryptoVenue(venue.id, { archived: !venue.archived });
      setMessage(venue.archived ? `${venue.name} torna nel valore.` : `${venue.name} archiviata: resta qui, fuori dal valore.`);
      await load();
    } catch (currentError) { setError(errorMessage(currentError)); }
  }

  async function removeAddress(address: CryptoAddress) {
    const ok = await confirm({
      title: "Togli l'indirizzo",
      message: `Togliere ${address.label ?? shortAddress(address.display)} dal wallet? I suoi saldi, anche quelli dei giorni passati, escono dal valore e dalla storia.`,
      confirmLabel: "Togli", danger: true
    });
    if (!ok) return;
    try {
      await deleteCryptoAddress(address.id);
      setMessage("Indirizzo tolto.");
      await load();
    } catch (currentError) { setError(errorMessage(currentError)); }
  }

  if (!venues) {
    return <main className="workspace-page">{error ? <div className="error-banner">{error}</div> : <PageSkeleton tiles={0} rows={6} />}</main>;
  }

  const groups: { key: string; label: string; items: CryptoVenue[]; value: number | null }[] = [
    { key: "self", label: CUSTODY_LABELS.self, items: venues.filter((v) => !v.archived && v.custody === "self"), value: custody.self },
    { key: "platform", label: CUSTODY_LABELS.platform, items: venues.filter((v) => !v.archived && v.custody === "platform"), value: custody.platform },
    { key: "archived", label: "Archiviate", items: venues.filter((v) => v.archived), value: null },
  ];

  const menu = selected ? <MoreMenu label={`Altre azioni su ${selected.name}`} items={[
    ...(selected.kind === "wallet" ? [{ label: "Aggiungi un indirizzo", icon: "plus" as const, onSelect: () => { setEditAddress(null); setPanel("address"); } }] : []),
    ...(selected.kind === "manual" && selected.custody === "self" && !selected.archived ? [{ label: "Collega un indirizzo", icon: "link" as const, hint: "i saldi si leggono dalla catena", onSelect: () => setPanel("link") }] : []),
    ...(selected.kind === "exchange" ? [{ label: "Sostituisci la chiave", icon: "lock" as const, hint: "per il rinnovo", onSelect: () => setPanel("key") }] : []),
    { label: "Modifica", icon: "edit", onSelect: () => setPanel("edit") },
    { label: selected.archived ? "Riporta nel valore" : "Archivia", hint: selected.archived ? undefined : "fuori dal valore, con la storia", onSelect: () => void archive(selected) },
    ...(canDelete ? [{ label: "Elimina", icon: "x" as const, danger: true, separated: true, onSelect: () => void remove(selected) }] : []),
  ]} /> : null;

  return <main className="workspace-page crypto-page">
    <section className="page-section">
      <div className="page-band full-bleed">
        <PageHead eyebrow="Cripto" title="Wallet ed exchange"
          actions={<button type="button" className="button button-primary" onClick={() => setPanel("create")}><Icon name="plus" />Aggiungi</button>} />
      </div>
      {error ? <div className="error-banner">{error}</div> : null}
      {message ? <div className="status-banner" role="status">{message}</div> : null}

      {!venues.length ? <Card title="Nessuna venue">
        <p>Una venue è il posto dove stanno le monete: un wallet, un exchange, il conto di una piattaforma. Con <b>Aggiungi</b> inserisci l'xpub di un conto Bitcoin, un indirizzo EVM, Solana o Cosmos, o la chiave in sola lettura di un exchange, e l'app ne legge i saldi; oppure crea una venue manuale e dichiara le quantità.</p>
        {!assets.length ? <p className="card-note">Gli asset di una venue manuale si aggiungono prima in <Link to="/crypto/assets">Asset e prezzi</Link>; quelli di un wallet entrano da soli o si riconoscono in <Link to="/crypto/checks">Verifiche</Link>.</p> : null}
      </Card> : <div className="crypto-venues">
        <Card flush className="venue-list-card">
          <nav className="venue-list" aria-label="Wallet ed exchange">
            {groups.map((group) => group.items.length ? <div key={group.key}>
              <div className="venue-group">{group.label}{group.value != null ? <> · <span className="figure">{formatCurrency(group.value)}</span></> : null}</div>
              {group.items.map((venue) => {
                const source = venueSource(venue);
                return <button key={venue.id} type="button" className="venue-item" aria-current={venue.id === selected?.id}
                  onClick={() => select(venue.id)}>
                  <span className="venue-ico"><Icon name={venue.kind === "wallet" ? "link" : venue.kind === "exchange" ? "swap" : venue.custody === "self" ? "lock" : "bank"} /></span>
                  <b>{venue.name}</b>
                  <span className="figure">{formatCurrency(venue.value_eur)}</span>
                  <span className={`src ${source.tone}`}>{source.text}</span>
                </button>;
              })}
            </div> : null)}
          </nav>
        </Card>
        {selected ? selected.kind === "wallet"
          ? <WalletDetail key={selected.id} venue={selected} menu={menu} reading={reading === selected.id} canDelete={canDelete}
            onRead={() => void read(selected)} onEditAddress={(address) => { setEditAddress(address); setPanel("address"); }}
            onRemoveAddress={(address) => void removeAddress(address)} />
          : selected.kind === "exchange"
          ? <ExchangeDetail key={selected.id} venue={selected} menu={menu} reading={reading === selected.id}
            onRead={() => void read(selected)} onReplaceKey={() => setPanel("key")} />
          : <ManualDetail key={selected.id} venue={selected} assets={assets} menu={menu}
            onSaved={async (text) => { setMessage(text); await load(); }} onError={setError} /> : null}
      </div>}
    </section>
    {panel === "create" || panel === "edit" ? <VenuePanel venue={panel === "edit" ? selected : null} onClose={() => setPanel(null)}
      onDone={async (venue, text, readNow) => {
        setPanel(null);
        setMessage(text);
        await load();
        select(venue.id);
        if (readNow) await read(venue);
      }} /> : null}
    {panel === "key" && selected?.kind === "exchange" ? <KeyPanel venue={selected} onClose={() => setPanel(null)}
      onDone={async (text) => {
        setPanel(null);
        setMessage(text);
        await load();
        await read(selected);
      }} /> : null}
    {panel === "link" && selected && venues ? <LinkPanel venue={selected} venues={venues} onClose={() => setPanel(null)}
      onDone={async (text, linked) => {
        setPanel(null);
        setMessage(text);
        await load();
        await readLinked(linked);
      }} /> : null}
    {panel === "address" && selected ? <AddressPanel venue={selected} address={editAddress} onClose={() => setPanel(null)}
      onDone={async (text, readNow) => {
        setPanel(null);
        setMessage(text);
        await load();
        if (readNow) await read(selected);
      }} /> : null}
  </main>;
}

// ------------------------------------------------------------------ wallet

function WalletDetail({ venue, menu, reading, canDelete, onRead, onEditAddress, onRemoveAddress }: {
  venue: CryptoVenue;
  menu: React.ReactNode;
  reading: boolean;
  canDelete: boolean;
  onRead: () => void;
  onEditAddress: (address: CryptoAddress) => void;
  onRemoveAddress: (address: CryptoAddress) => void;
}) {
  const family = familyOf(venue);
  const reads = readsOf(venue);
  const failed = reads.filter((item) => item.read.status === "error");
  const source = venueSource(venue);
  const lastOk = reads.filter((item) => item.read.ok_at).sort((a, b) => (b.read.ok_at ?? "").localeCompare(a.read.ok_at ?? ""))[0];
  const held = new Set(venue.holdings.map((holding) => `${holding.address_id}:${holding.network}`));
  const bitcoinRead = family === "bitcoin" ? reads[0]?.read : undefined;
  const bitcoinDetail = bitcoinRead?.detail as BitcoinReadDetail | null | undefined;
  const holdings = [...venue.holdings].sort((a, b) => (a.network ?? "").localeCompare(b.network ?? "") || (b.value_eur ?? 0) - (a.value_eur ?? 0));

  return <Card className="venue-detail">
    <div className="venue-detail-head">
      <div>
        <span className="eyebrow">Wallet · {family ? FAMILY_LABELS[family] : NETWORK_LABELS[venue.addresses[0]?.networks[0] ?? ""] ?? ""}</span>
        <h2>{venue.name}{venue.archived ? <> <Pill tone="neutral">archiviata</Pill></> : null}</h2>
        <span className={`src ${source.tone}`}>{source.text}</span>
      </div>
      <div className="venue-detail-actions">
        <button type="button" className="button" disabled={reading || venue.archived} onClick={onRead}>
          <Icon name="refresh" />{reading ? "Lettura in corso…" : "Verifica ora"}
        </button>
        {menu}
      </div>
    </div>
    {failed.length ? <WarnStrip items={failed.map(({ address, read }) =>
      `${NETWORK_LABELS[read.network] ?? read.network}${venue.addresses.length > 1 ? ` (${address.label ?? shortAddress(address.display)})` : ""}: ${read.message ?? "lettura non riuscita"}. ${read.ok_at ? `Resta il saldo letto il ${formatDateTime(read.ok_at)}.` : "Nessun saldo letto finora."}`)} /> : null}
    <div className="venue-facts">
      <div><span className="label">Valore</span><b className="figure">{formatCurrency(venue.value_eur)}</b>{venue.unpriced ? <span className="sub">{venue.unpriced} senza prezzo, esclusi</span> : null}</div>
      {family === "bitcoin" ? <>
        <div><span className="label">Conto</span><b>{venue.addresses.length === 1 ? ACCOUNT_TYPE_LABELS[venue.addresses[0].account_type ?? "native"] : `${venue.addresses.length} conti`}</b>
          <span className="sub mono">{venue.addresses.map((address) => address.display).join(" · ")}</span></div>
        <div><span className="label">Indirizzi</span><b>{bitcoinDetail ? `${formatInteger(bitcoinDetail.used)} ${bitcoinDetail.used === 1 ? "usato" : "usati"}` : NOT_APPLICABLE}</b>
          <span className="sub">derivati in casa, letti fino a 20 vuoti di fila</span></div>
      </> : family === "evm" ? <div><span className="label">Indirizzi</span><b>{venue.addresses.length}</b><span className="sub">lo stesso indirizzo vale su ogni rete</span></div>
        : <div><span className="label">{venue.addresses.length === 1 ? "Catena" : "Indirizzi"}</span>
          <b>{venue.addresses.length === 1 ? NETWORK_LABELS[venue.addresses[0].networks[0]] ?? venue.addresses[0].networks[0] : venue.addresses.length}</b>
          <span className="sub">{family === "cosmos" ? "riconosciuta dal prefisso dell'indirizzo" : "SOL e token, liquid staking compreso"}</span></div>}
      <div><span className="label">Ultima lettura</span><b>{lastOk?.read.ok_at ? formatDateTime(lastOk.read.ok_at) : "mai"}</b>
        <span className="sub">{lastOk ? `${lastOk.read.provider ?? ""} · ${NETWORK_LABELS[lastOk.read.network]}, blocco ${formatBlock(lastOk.read.block)}` : "usa «Verifica ora»"}</span></div>
    </div>

    <div className="table-wrap"><table className="data-table compact-table">
      <thead><tr><th>{family === "bitcoin" ? "xpub" : "Indirizzo"}</th><th>Etichetta</th><th>{family === "bitcoin" ? "Tipo" : family === "evm" ? "Reti lette" : "Catena"}</th><th aria-hidden="true" /></tr></thead>
      <tbody>{venue.addresses.map((address) => <tr key={address.id}>
        <td className="mono" title={address.fingerprint ? `impronta ${address.fingerprint}` : address.display}>{family === "bitcoin" ? address.display : shortAddress(address.display)}</td>
        <td>{address.label ?? <span className="muted">{NOT_APPLICABLE}</span>}</td>
        <td>{family === "bitcoin" ? ACCOUNT_TYPE_LABELS[address.account_type ?? "native"] : address.networks.map((network) => {
          const read = address.reads?.find((item) => item.network === network);
          const state = !read ? "mai letta" : read.status === "error" ? "fallita" : held.has(`${address.id}:${network}`) ? "" : "vuoto";
          return <span key={network} className={`net-chip${state === "fallita" ? " error" : state ? " zero" : ""}`}>{NETWORK_LABELS[network]}{state ? ` · ${state}` : ""}</span>;
        })}</td>
        <td className="num"><span className="row-actions">
          <button type="button" className="icon-button" aria-label={`Modifica ${address.label ?? address.display}`} onClick={() => onEditAddress(address)}><Icon name="edit" size={14} /></button>
          {canDelete ? <button type="button" className="icon-button" aria-label={`Togli ${address.label ?? address.display}`} onClick={() => onRemoveAddress(address)}><Icon name="x" size={14} /></button> : null}
        </span></td>
      </tr>)}</tbody>
    </table></div>

    {bitcoinDetail?.funded.length ? <div>
      <div className="sect-title">Indirizzi con saldo <span className="muted">{bitcoinDetail.funded.length} di {formatInteger(bitcoinDetail.used)} {bitcoinDetail.used === 1 ? "usato" : "usati"}</span></div>
      <div className="table-wrap"><table className="data-table compact-table">
        <thead><tr><th>Indirizzo</th><th>Percorso</th><th className="num">Transazioni</th><th className="num">Saldo</th></tr></thead>
        <tbody>{bitcoinDetail.funded.map((item) => <tr key={item.path}>
          <td className="mono" title={item.address}>{shortAddress(item.address)}</td>
          <td className="mono">…/{item.path}</td>
          <td className="num">{formatInteger(item.transactions)}</td>
          <td className="num figure">{formatQuantity(satoshiToBtc(item.satoshi))}</td>
        </tr>)}</tbody>
      </table></div>
      {bitcoinDetail.pending ? <p className="card-note">In attesa di conferma: {formatQuantity(bitcoinDetail.pending)} BTC, fuori dal saldo finché non entrano in un blocco.</p> : null}
    </div> : null}

    <div>
      <div className="sect-title">{family === "bitcoin" ? "Saldo" : family === "evm" ? "Saldi per rete" : "Saldi"}</div>
      <div className="table-wrap"><table className="data-table compact-table">
        <thead><tr><th>Asset</th><th>{family === "evm" || family === "bitcoin" ? "Rete" : family === "solana" ? "Mint" : "Denominazione"}</th><th className="num">Quantità</th><th className="num">Valore</th></tr></thead>
        <tbody>
          {holdings.length ? holdings.map((holding) => <tr key={`${holding.address_id}:${holding.network}:${holding.asset.id}`}>
            <td><div className="asset-cell"><AssetBadge asset={holding.asset} size={24} /><span><b>{holding.asset.symbol}</b><span className="sub">{holding.asset.name}</span></span></div></td>
            <td>{family === "solana" || family === "cosmos"
              ? holding.contract ? <span className="mono" title={holding.contract}>{shortAddress(holding.contract)}</span> : <span className="muted">moneta della catena</span>
              : NETWORK_LABELS[holding.network ?? ""] ?? NOT_APPLICABLE}</td>
            <td className="num figure" title={holding.quantity}>{formatQuantity(holding.quantity)}</td>
            <td className="num">{holding.value_eur != null ? formatCurrency(holding.value_eur) : <Pill tone="estimate">senza prezzo</Pill>}</td>
          </tr>) : <tr><td colSpan={4} className="muted">{reads.length ? "Nessun saldo." : "Ancora nessuna lettura: usa «Verifica ora»."}</td></tr>}
        </tbody>
        {holdings.length ? <tfoot><tr><td>Totale</td><td /><td /><td className="num">{formatCurrency(venue.value_eur)}</td></tr></tfoot> : null}
      </table></div>
      {family !== "bitcoin" ? <p className="card-note">Contano solo gli asset in anagrafica: i token trovati e non riconosciuti stanno in <Link to="/crypto/checks">Verifiche</Link>, fuori dal valore.{family === "cosmos" ? " Un token si riconosce dalla denominazione intera: chi è lo dice il chain-registry." : ""}</p> : null}
    </div>
    <VenueReconcile venueId={venue.id} />
    <p className="card-note"><b>Riservatezza.</b> {family === "bitcoin"
      ? "Il fornitore riceve gli indirizzi derivati uno alla volta e vede l'IP di casa; l'xpub non lascia l'app."
      : family === "cosmos" ? "Il fornitore riceve l'indirizzo e vede l'IP di casa. Lo stesso indirizzo, con un altro prefisso, rivela anche i conti sulle altre catene."
      : "Il fornitore di ogni rete riceve l'indirizzo e vede l'IP di casa."} Le letture partono da «Verifica ora» e dalla verifica automatica di ogni giorno.</p>
  </Card>;
}

/** Letto e atteso per la sola venue: dice subito se il registro torna. */
function VenueReconcile({ venueId }: { venueId: string }) {
  const [rows, setRows] = useState<ReconcileRow[] | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    getCryptoReconcile(controller.signal)
      .then((payload) => setRows(payload.rows.filter((row) => row.venue_id === venueId && row.status !== "not_read")))
      .catch(() => setRows(null));
    return () => controller.abort();
  }, [venueId]);
  if (!rows?.length) return null;
  const open = rows.filter((row) => row.status === "mismatch").length;
  return <div>
    <div className="sect-title">Letto e atteso <span className="muted">dal registro delle operazioni, a oggi</span></div>
    <div className="table-wrap"><table className="data-table compact-table">
      <thead><tr><th>Asset</th><th className="num">Letto</th><th className="num">Atteso</th><th className="num">Differenza</th><th>Stato</th></tr></thead>
      <tbody>{rows.map((row) => <tr key={`${row.network}:${row.asset.id}`}>
        <td><b>{row.asset.symbol}</b>{row.network && rows.some((other) => other.network !== row.network) ? <span className="sub">{NETWORK_LABELS[row.network] ?? row.network}</span> : null}</td>
        <td className="num figure" title={row.read}>{formatQuantity(row.read)}</td>
        <td className="num figure" title={row.expected}>{formatQuantity(row.expected)}</td>
        <td className="num figure" title={row.difference}>{row.status === "ok" ? "0" : signedQuantity(row.difference, "").trim()}</td>
        <td>{row.status === "ok" ? <span className="status-ok">torna</span>
          : row.status === "explained" ? <span className="muted">spiegata{row.explanation ? ` · ${row.explanation.note}` : ""}</span>
          : <span className="status-warn">da spiegare</span>}</td>
      </tr>)}</tbody>
    </table></div>
    {open ? <p className="card-note">Le differenze si spiegano o si rettificano in <Link to="/crypto/checks">Verifiche</Link>.</p> : null}
  </div>;
}

// ------------------------------------------------------------------ exchange

function ExchangeDetail({ venue, menu, reading, onRead, onReplaceKey }: {
  venue: CryptoVenue;
  menu: React.ReactNode;
  reading: boolean;
  onRead: () => void;
  onReplaceKey: () => void;
}) {
  const credential = venue.credential;
  const source = venueSource(venue);
  const left = credential?.expires_in_days ?? null;
  const expiring = left != null && left <= 14;
  const holdings = [...venue.holdings].sort((a, b) => (b.value_eur ?? 0) - (a.value_eur ?? 0));
  const warnings = [
    ...(credential?.status === "error" ? [`${credential.message ?? "Lettura non riuscita"}. ${credential.ok_at ? `Resta il saldo letto il ${formatDateTime(credential.ok_at)}.` : "Nessun saldo letto finora."}`] : []),
    ...(expiring ? [left! < 0 ? "La chiave è scaduta: creane una nuova in sola lettura e usa «Sostituisci la chiave»."
      : `La chiave scade ${left === 0 ? "oggi" : left === 1 ? "domani" : `tra ${left} giorni`}: creane una nuova in sola lettura e usa «Sostituisci la chiave».`] : []),
  ];
  const unrecognized = credential?.detail?.unrecognized ?? [];

  return <Card className="venue-detail">
    <div className="venue-detail-head">
      <div>
        <span className="eyebrow">Exchange · {credential?.exchange_label ?? (venue.exchange ? EXCHANGE_LABELS[venue.exchange] : "")}</span>
        <h2>{venue.name}{venue.archived ? <> <Pill tone="neutral">archiviata</Pill></> : null}</h2>
        <span className={`src ${source.tone}`}>{source.text}</span>
      </div>
      <div className="venue-detail-actions">
        <button type="button" className="button" disabled={reading || venue.archived || !credential} onClick={onRead}>
          <Icon name="refresh" />{reading ? "Lettura in corso…" : "Verifica ora"}
        </button>
        {menu}
      </div>
    </div>
    {warnings.length ? <WarnStrip items={warnings} /> : null}
    <div className="venue-facts">
      <div><span className="label">Valore</span><b className="figure">{formatCurrency(venue.value_eur)}</b>{venue.unpriced ? <span className="sub">{venue.unpriced} senza prezzo, esclusi</span> : null}</div>
      <div><span className="label">Chiave</span><b className="mono">{credential?.key_hint ?? NOT_APPLICABLE}</b>
        <span className="sub">{credential ? <>{credential.read_only ? "sola lettura" : "non in sola lettura"}{credential.permissions.length ? ` · ${credential.permissions.join(", ")}` : ""}</> : "nessuna chiave"}</span></div>
      <div><span className="label">Scadenza</span><b>{credential?.expires_at ? formatDate(credential.expires_at.slice(0, 10)) : "nessuna"}</b>
        <span className="sub">{credential?.expires_at ? (left != null && left >= 0 ? `tra ${left} giorni` : "scaduta") : "l'exchange non la dichiara"}{credential?.ips.length ? ` · IP ${credential.ips.join(", ")}` : " · nessun IP autorizzato"}</span></div>
      <div><span className="label">Ultima lettura</span><b>{credential?.ok_at ? formatDateTime(credential.ok_at) : "mai"}</b>
        <span className="sub">{credential?.detail?.accounts.length ? `conti: ${credential.detail.accounts.map((account) => ACCOUNT_LABELS[account] ?? account).join(", ")}` : "usa «Verifica ora»"}</span></div>
    </div>

    <div>
      <div className="sect-title">Saldi</div>
      <div className="table-wrap"><table className="data-table compact-table">
        <thead><tr><th>Asset</th><th>Comparto</th><th className="num">Quantità</th><th className="num">Valore</th></tr></thead>
        <tbody>
          {holdings.length ? holdings.map((holding) => <tr key={`${holding.asset.id}:${holding.compartment}`}>
            <td><div className="asset-cell"><AssetBadge asset={holding.asset} size={24} /><span><b>{holding.asset.symbol}</b><span className="sub">{holding.asset.name}</span></span></div></td>
            <td>{COMPARTMENT_LABELS[holding.compartment]}</td>
            <td className="num figure" title={holding.quantity}>{formatQuantity(holding.quantity)}</td>
            <td className="num">{holding.value_eur != null ? formatCurrency(holding.value_eur) : <Pill tone="estimate">senza prezzo</Pill>}</td>
          </tr>) : <tr><td colSpan={4} className="muted">{credential?.ok_at ? "Nessun saldo." : "Ancora nessuna lettura: usa «Verifica ora»."}</td></tr>}
        </tbody>
        {holdings.length ? <tfoot><tr><td>Totale</td><td /><td /><td className="num">{formatCurrency(venue.value_eur)}</td></tr></tfoot> : null}
      </table></div>
      {unrecognized.length ? <p className="card-note">Fuori dal valore perché il ticker non è riconosciuto: {unrecognized.join(", ")}. Associali a un asset in <Link to="/crypto/checks">Verifiche</Link>.</p> : null}
      {credential?.detail?.notes.map((note) => <p key={note} className="card-note">{note}</p>)}
    </div>
    <p className="card-note"><b>Sicurezza.</b> La chiave è in sola lettura e sta cifrata nel database: non si rivede, e non può spostare fondi. Il conto unificato e Funding si sommano: conta lo spot. {credential ? <button type="button" className="link-action" onClick={onReplaceKey}>Sostituisci la chiave</button> : null}</p>
  </Card>;
}

// ------------------------------------------------------------------ manuale

function ManualDetail({ venue, assets, menu, onSaved, onError }: {
  venue: CryptoVenue;
  assets: CryptoAsset[];
  menu: React.ReactNode;
  onSaved: (message: string) => Promise<void>;
  onError: (message: string) => void;
}) {
  const counter = useRef(0);
  const initial = () => venue.holdings.map((holding) => ({
    key: ++counter.current, asset_id: holding.asset.id, compartment: holding.compartment, quantity: toInput(holding.quantity)
  }));
  const [rows, setRows] = useState<DraftRow[]>(initial);
  const [saving, setSaving] = useState(false);
  const byId = new Map(assets.map((asset) => [asset.id, asset]));
  const values = new Map(venue.holdings.map((holding) => [`${holding.asset.id}:${holding.compartment}`, holding]));
  // Stesso contenuto in qualunque ordine: dopo il salvataggio il server li riordina.
  const signature = (items: DraftRow[]) => JSON.stringify(items.map(({ asset_id, compartment, quantity }) => `${asset_id}:${compartment}:${quantity.trim()}`).sort());
  const dirty = signature(rows) !== signature(initial());

  function change(key: number, patch: Partial<DraftRow>) {
    setRows((current) => current.map((row) => row.key === key ? { ...row, ...patch } : row));
  }

  async function save(event?: FormEvent) {
    event?.preventDefault();
    const filled = rows.filter((row) => row.asset_id && row.quantity.trim());
    setSaving(true);
    try {
      await saveCryptoBalances(venue.id, filled.map(({ asset_id, compartment, quantity }) => ({ asset_id, compartment, quantity: quantity.trim() })));
      await onSaved(`Saldi di ${venue.name} salvati con la data di oggi.`);
    } catch (currentError) {
      onError(errorMessage(currentError));
    } finally {
      setSaving(false);
    }
  }

  return <Card className="venue-detail">
    <div className="venue-detail-head">
      <div>
        <span className="eyebrow">{venue.custody === "self" ? "Autocustodia" : "Piattaforma"} · manuale</span>
        <h2>{venue.name}{venue.archived ? <> <Pill tone="neutral">archiviata</Pill></> : null}</h2>
        <span className="src manual">{venue.balances_day ? `Saldi dichiarati il ${formatDate(venue.balances_day)}` : "Nessun saldo dichiarato"}</span>
      </div>
      <div className="venue-detail-actions">
        <button type="button" className="button button-primary" disabled={saving || !dirty} onClick={() => void save()}>Salva i saldi di oggi</button>
        {menu}
      </div>
    </div>
    <div className="venue-facts">
      <div><span className="label">Valore</span><b className="figure">{formatCurrency(venue.value_eur)}</b>{venue.unpriced ? <span className="sub">{venue.unpriced} senza prezzo, esclusi</span> : null}</div>
      <div><span className="label">Lettura</span><b>a mano</b><span className="sub">correggi le quantità e salva: la data diventa quella di oggi</span></div>
      {venue.note ? <div><span className="label">Nota</span><span>{venue.note}</span></div> : null}
    </div>
    <form onSubmit={(event) => void save(event)}>
      <div className="table-wrap"><table className="data-table compact-table balances-table">
        <thead><tr><th>Asset</th><th>Comparto</th><th className="num">Quantità</th><th className="num">Valore</th><th aria-hidden="true" /></tr></thead>
        <tbody>
          {rows.map((row) => {
            const asset = byId.get(row.asset_id);
            const saved = values.get(`${row.asset_id}:${row.compartment}`);
            return <tr key={row.key}>
              <td><div className="asset-cell">
                {asset ? <AssetBadge asset={asset} size={24} /> : null}
                <select aria-label="Asset" value={row.asset_id} onChange={(event) => change(row.key, { asset_id: event.target.value })}>
                  <option value="">Scegli…</option>
                  {assets.map((item) => <option key={item.id} value={item.id}>{item.symbol} · {item.name}</option>)}
                </select>
              </div></td>
              <td><select aria-label="Comparto" value={row.compartment} onChange={(event) => change(row.key, { compartment: event.target.value as Compartment })}>
                {[...new Set([...MANUAL_COMPARTMENTS, row.compartment])].map((value) => <option key={value} value={value}>{COMPARTMENT_LABELS[value]}</option>)}
              </select></td>
              <td className="num"><input className="figure quantity-input" inputMode="decimal" aria-label={`Quantità di ${asset?.symbol ?? "asset"}`}
                value={row.quantity} onChange={(event) => change(row.key, { quantity: event.target.value })} /></td>
              <td className="num">{saved && toInput(saved.quantity) === row.quantity.trim()
                ? (saved.value_eur != null ? formatCurrency(saved.value_eur) : <Pill tone="estimate">senza prezzo</Pill>)
                : <span className="muted">{NOT_APPLICABLE}</span>}</td>
              <td className="num"><button type="button" className="icon-button" aria-label="Togli la riga"
                onClick={() => setRows((current) => current.filter((item) => item.key !== row.key))}><Icon name="x" size={14} /></button></td>
            </tr>;
          })}
          <tr><td colSpan={5}>
            <button type="button" className="link-action" disabled={!assets.length}
              onClick={() => setRows((current) => [...current, { key: ++counter.current, asset_id: "", compartment: "available", quantity: "" }])}>
              <Icon name="plus" size={14} />Aggiungi un asset
            </button>
            {!assets.length ? <span className="muted"> · prima aggiungilo in <Link to="/crypto/assets">Asset e prezzi</Link></span> : null}
          </td></tr>
        </tbody>
        <tfoot><tr><td>Totale</td><td /><td /><td className="num">{formatCurrency(venue.value_eur)}</td><td /></tr></tfoot>
      </table></div>
    </form>
    <p className="card-note">Un asset tolto dalla tabella esce dal valore da oggi; i saldi dei giorni passati restano. Il valore di una riga modificata si vede dopo il salvataggio.</p>
  </Card>;
}

// ------------------------------------------------------------------ pannelli

const ADDRESS_HINTS: Record<Family, string> = {
  bitcoin: "Ledger Live → conto Bitcoin → ingranaggio → Avanzate → xpub. Mai la frase di recupero né una chiave privata (xprv).",
  evm: "L'indirizzo pubblico, lo stesso su ogni rete EVM.",
  solana: "L'indirizzo pubblico del conto Solana (Ledger Live, Phantom, Solflare). Si leggono SOL e token, liquid staking compreso.",
  cosmos: "L'indirizzo pubblico, da Keplr o da Ledger Live. Catene lette: Cosmos Hub (cosmos1…), Osmosis (osmo1…), Crypto.org (cro1…).",
};
const ADDRESS_PLACEHOLDERS: Record<Family, string> = {
  bitcoin: "xpub6…, zpub6…", evm: "0x…", solana: "indirizzo in base58", cosmos: "cosmos1…, osmo1…, cro1…",
};

/** La catena riconosciuta dal prefisso di un indirizzo Cosmos, sotto il campo. */
function CosmosPrefix({ value }: { value: string }) {
  if (value.trim().length < 39) return null;
  const chain = cosmosChainOf(value);
  const prefix = value.trim().toLowerCase().slice(0, value.trim().lastIndexOf("1"));
  return chain
    ? <p className="panel-note prefix-note"><span className="status-ok">✓</span> <b>{NETWORK_LABELS[chain]}</b>, dal prefisso <span className="mono">{prefix}</span></p>
    : <p className="panel-note prefix-note status-warn">Il prefisso «{prefix}» non è di una catena letta: per lei crea una venue manuale.</p>;
}

/** I campi di un indirizzo: xpub con il tipo di conto, 0x… con le reti, Solana o Cosmos. */
function AddressFields({ family, value, accountType, networks, label, editing, onChange }: {
  family: Family;
  value: string;
  accountType: AccountType;
  networks: EvmNetworkId[];
  label: string;
  editing: boolean;
  onChange: (patch: { value?: string; accountType?: AccountType; networks?: EvmNetworkId[]; label?: string }) => void;
}) {
  return <>
    {!editing ? <label className="field-stack compact-field">
      <span>{family === "bitcoin" ? "xpub del conto" : "Indirizzo"}</span>
      <input className="mono" value={value} spellCheck={false} autoComplete="off" onChange={(event) => onChange({ value: event.target.value })}
        placeholder={ADDRESS_PLACEHOLDERS[family]} />
      <small className="field-hint">{ADDRESS_HINTS[family]}</small>
    </label> : null}
    {!editing && family === "cosmos" ? <CosmosPrefix value={value} /> : null}
    {family === "solana" || family === "cosmos" ? null : family === "bitcoin" ? <div className="field-stack compact-field">
      <span>Tipo di conto</span>
      <select value={accountType} aria-label="Tipo di conto" onChange={(event) => onChange({ accountType: event.target.value as AccountType })}>
        {(Object.keys(ACCOUNT_TYPE_LABELS) as AccountType[]).map((key) => <option key={key} value={key}>{ACCOUNT_TYPE_LABELS[key]}</option>)}
      </select>
      <small className="field-hint">Ledger Live mostra «xpub» per ogni tipo: scegli quello scritto sul conto. Un zpub è sempre Native SegWit.</small>
    </div> : <fieldset className="field-stack compact-field network-choice">
      <legend>Reti su cui lo usi</legend>
      <div>{EVM_NETWORKS.map((network) => <label key={network} className="check-line">
        <input type="checkbox" checked={networks.includes(network)}
          onChange={(event) => onChange({ networks: event.target.checked ? [...networks, network] : networks.filter((item) => item !== network) })} />
        {NETWORK_LABELS[network]}
      </label>)}</div>
      <small className="field-hint">Ogni rete è una lettura a sé. Su Base e BNB Chain si leggono la moneta della rete e gli asset in anagrafica: per quelle reti non c'è un indicizzatore gratuito che trovi i token nuovi.</small>
    </fieldset>}
    <label className="field-stack compact-field">
      <span>Etichetta</span>
      <input value={label} maxLength={80} placeholder="Facoltativa" onChange={(event) => onChange({ label: event.target.value })} />
    </label>
  </>;
}

function VenuePanel({ venue, onClose, onDone }: {
  venue: CryptoVenue | null;
  onClose: () => void;
  onDone: (venue: CryptoVenue, message: string, readNow: boolean) => Promise<void>;
}) {
  const [kind, setKind] = useState<"wallet" | "exchange" | "manual">("wallet");
  const [exchange, setExchange] = useState<ExchangeId>("bybit_eu");
  const [key, setKey] = useState<ExchangeKey>({ api_key: "", api_secret: "", passphrase: "" });
  const [name, setName] = useState(venue?.name ?? "");
  const [custody, setCustody] = useState<Custody>(venue?.custody ?? "self");
  const [note, setNote] = useState(venue?.note ?? "");
  const [container, setContainer] = useState(venue?.tax_container ?? "");
  const [withheld, setWithheld] = useState(venue?.stamp_duty_paid ?? false);
  const [family, setFamily] = useState<Family>("bitcoin");
  const [value, setValue] = useState("");
  const [accountType, setAccountType] = useState<AccountType>("native");
  const [networks, setNetworks] = useState<EvmNetworkId[]>(["ethereum"]);
  const [label, setLabel] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const wallet = !venue && kind === "wallet";
  const linked = !venue && kind === "exchange";

  async function submit(event: FormEvent) {
    event.preventDefault();
    const finalName = name.trim() || (linked ? EXCHANGE_LABELS[exchange] : "");
    if (!finalName) { setError("Dai un nome alla venue."); return; }
    if (wallet && !value.trim()) { setError(family === "bitcoin" ? "Incolla l'xpub del conto." : "Incolla l'indirizzo."); return; }
    if (linked && (!key.api_key.trim() || !key.api_secret.trim())) { setError("Incolla la chiave API e il suo segreto."); return; }
    setSaving(true);
    setError("");
    try {
      const base = { name: finalName, custody: wallet ? "self" as const : custody, note: note.trim() || null };
      if (venue) {
        const saved = await updateCryptoVenue(venue.id, { ...base, tax_container: container.trim() || null, stamp_duty_paid: withheld });
        await onDone(saved, `${saved.name} aggiornata.`, false);
        return;
      }
      if (linked) {
        const saved = await createCryptoVenue({ ...base, custody: "platform", kind: "exchange", exchange, credentials: cleanKey(key, exchange) });
        await onDone(saved, `${saved.name} collegato: la chiave è in sola lettura.`, true);
        return;
      }
      const saved = await createCryptoVenue(wallet ? {
        ...base, kind: "wallet", family,
        addresses: [addressInput(family, value, accountType, networks, label)]
      } : base);
      await onDone(saved, wallet ? `${saved.name} creato.` : `${saved.name} creata: dichiara le quantità e salva.`, wallet);
    } catch (currentError) {
      setError(errorMessage(currentError));
      setSaving(false);
    }
  }

  return <SidePanel title={venue ? `Modifica ${venue.name}` : "Aggiungi"} onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit}>
      {!venue ? <SegmentedControl ariaLabel="Tipo" value={kind} onChange={(next) => setKind(next as "wallet" | "manual")}
        options={[{ value: "wallet", label: "Wallet" }, { value: "exchange", label: "Exchange" }, { value: "manual", label: "Manuale" }]} /> : null}
      <label className="field-stack compact-field">
        <span>Nome</span>
        <input value={name} maxLength={80} placeholder={wallet ? "Ledger · Bitcoin" : linked ? EXCHANGE_LABELS[exchange] : "Ledger · Solana, Conto Nexo…"} onChange={(event) => setName(event.target.value)} />
        <small className="field-hint">Come lo vuoi vedere nelle tabelle.</small>
      </label>
      {linked ? <ExchangeKeyFields exchange={exchange} value={key} onExchange={(next) => {
        if (!name.trim() || name === EXCHANGE_LABELS[exchange]) setName(EXCHANGE_LABELS[next]);
        setExchange(next);
      }} onChange={setKey} /> : wallet ? <>
        <div className="field-stack compact-field">
          <span>Catena</span>
          <SegmentedControl ariaLabel="Catena" value={family} onChange={(next) => setFamily(next as Family)}
            options={(Object.keys(FAMILY_LABELS) as Family[]).map((item) => ({ value: item, label: FAMILY_LABELS[item] }))} />
          <small className="field-hint">EVM: Ethereum e reti compatibili. Altre catene (TON, THORChain…) non hanno un lettore: per loro crea una venue manuale.</small>
        </div>
        <AddressFields family={family} value={value} accountType={accountType} networks={networks} label={label} editing={false}
          onChange={(patch) => {
            if (patch.value !== undefined) {
              setValue(patch.value);
              if (patch.value.trim().startsWith("zpub")) setAccountType("native");
              if (patch.value.trim().startsWith("ypub")) setAccountType("segwit");
            }
            if (patch.accountType) setAccountType(patch.accountType);
            if (patch.networks) setNetworks(patch.networks);
            if (patch.label !== undefined) setLabel(patch.label);
          }} />
        <p className="panel-note">{family === "bitcoin"
          ? <><b>Un xpub non muove fondi, ma rivela tutta la storia del conto.</b> L'app lo tiene nel database e consegna ai fornitori solo gli indirizzi derivati, uno alla volta.</>
          : <>Solo l'indirizzo pubblico: l'app non chiede e non accetta chiavi private.</>}</p>
      </> : <>
        <div className="field-stack compact-field">
          <span>Dove stanno le monete</span>
          <SegmentedControl ariaLabel="Custodia" value={custody} onChange={(next) => setCustody(next as Custody)}
            options={[{ value: "self", label: "Autocustodia" }, { value: "platform", label: "Exchange o piattaforma" }]} />
          <small className="field-hint">Autocustodia: un wallet di cui hai le chiavi. Piattaforma: un exchange o un conto come Nexo.</small>
        </div>
        <label className="field-stack compact-field">
          <span>Nota</span>
          <input value={note} maxLength={500} placeholder="Facoltativa" onChange={(event) => setNote(event.target.value)} />
        </label>
        {venue ? <div className="field-stack compact-field">
          <span>Dichiarazione</span>
          <input aria-label="Contenitore della dichiarazione" value={container} maxLength={80} placeholder={venue.name} onChange={(event) => setContainer(event.target.value)} />
          <small className="field-hint">Il contenitore: la riga del quadro W in cui conta. Le venue con lo stesso nome sono una riga sola (per esempio «Ledger» per i wallet in autocustodia); vuoto, la venue da sola.{venue.container_history.length ? " Vale fino al primo cambio qui sotto." : ""}</small>
          <ContainerHistory venue={venue} />
          <Switch checked={withheld} onChange={setWithheld}><span className="switch-text">Il bollo lo trattiene l&apos;intermediario<span className="sub">L&apos;imposta sul valore di questa venue non è da versare.</span></span></Switch>
        </div> : null}
        {!venue ? <p className="panel-note">Una venue <b>manuale</b> serve per catene senza lettore (TON, THORChain…) e per piattaforme senza API, come Nexo e Nexo Pro: le quantità si dichiarano a mano, con la data. Se poi colleghi un indirizzo, diventa un wallet.</p> : null}
      </>}
      {error ? <div className="error-banner">{error}</div> : null}
      <PanelFormActions submit={venue ? "Salva" : wallet || linked ? "Salva e leggi i saldi" : "Crea"} disabled={saving} onCancel={onClose} />
    </form>
  </SidePanel>;
}

/** I cambi di contenitore dal 1° gennaio di un anno: si salvano subito, gli anni chiusi non si toccano. */
function ContainerHistory({ venue }: { venue: CryptoVenue }) {
  const [history, setHistory] = useState(venue.container_history);
  const [year, setYear] = useState(String(new Date().getFullYear() + 1));
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function run(action: () => Promise<CryptoVenue>) {
    setBusy(true);
    setError("");
    try {
      setHistory((await action()).container_history);
      setName("");
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setBusy(false);
    }
  }

  const label = (change: { container: string | null }) => change.container || `${venue.name} (da sola)`;
  return <div className="container-history">
    {history.length ? <ul>
      {history.map((change) => <li key={change.from_year}>
        <span>Dal 1° gennaio <b className="figure">{change.from_year}</b>: {label(change)}</span>
        <button className="button button-small" type="button" disabled={busy}
          aria-label={`Togli il cambio dal ${change.from_year}`}
          onClick={() => void run(() => removeCryptoContainerFrom(venue.id, change.from_year))}>Togli</button>
      </li>)}
    </ul> : null}
    <div className="container-history-add">
      <span>Cambia dal 1° gennaio</span>
      <input aria-label="Anno del cambio" className="figure" inputMode="numeric" value={year} maxLength={4} onChange={(event) => setYear(event.target.value.replace(/\D/g, ""))} />
      <input aria-label="Nuovo contenitore" value={name} maxLength={80} placeholder="Nuovo contenitore (vuoto: da sola)" onChange={(event) => setName(event.target.value)} />
      <button className="button button-small" type="button" disabled={busy || year.length !== 4}
        onClick={() => void run(() => setCryptoContainerFrom(venue.id, Number(year), name.trim() || null))}>Aggiungi</button>
    </div>
    <small className="field-hint">Per separare un contenitore da un anno in poi: gli anni prima restano come sono, e un anno chiuso non si cambia. Si salva subito.</small>
    {error ? <div className="error-banner">{error}</div> : null}
  </div>;
}

/** Il corpo di un indirizzo: il tipo di conto per un xpub, le reti per EVM, niente per Solana e Cosmos. */
function addressInput(family: Family, value: string, accountType: AccountType, networks: EvmNetworkId[], label: string): AddressInput {
  const base = { value: value.trim(), label: label.trim() || null };
  if (family === "bitcoin") return { ...base, account_type: accountType };
  if (family === "evm") return { ...base, networks };
  return base;
}

function cleanKey(key: ExchangeKey, exchange: ExchangeId): ExchangeKey {
  return {
    api_key: key.api_key.trim(),
    api_secret: key.api_secret.trim(),
    passphrase: exchange === "okx_eea" ? (key.passphrase ?? "").trim() || null : null
  };
}

/** Exchange, chiave, segreto e (OKX) passphrase; dopo il salvataggio non si rivedono. */
function ExchangeKeyFields({ exchange, value, onExchange, onChange }: {
  exchange: ExchangeId;
  value: ExchangeKey;
  /** Senza, l'exchange è fisso: si sta sostituendo la chiave. */
  onExchange?: (exchange: ExchangeId) => void;
  onChange: (value: ExchangeKey) => void;
}) {
  return <>
    {onExchange ? <div className="field-stack compact-field">
      <span>Exchange</span>
      <SegmentedControl ariaLabel="Exchange" value={exchange} onChange={(next) => onExchange(next as ExchangeId)}
        options={(Object.keys(EXCHANGE_LABELS) as ExchangeId[]).map((id) => ({ value: id, label: EXCHANGE_LABELS[id] }))} />
      <small className="field-hint">{EXCHANGE_HINTS[exchange]}</small>
    </div> : <p className="panel-note">{EXCHANGE_HINTS[exchange]}</p>}
    <label className="field-stack compact-field">
      <span>Chiave API</span>
      <input className="mono" value={value.api_key} spellCheck={false} autoComplete="off" placeholder="incolla la chiave"
        onChange={(event) => onChange({ ...value, api_key: event.target.value })} />
    </label>
    <label className="field-stack compact-field">
      <span>Segreto</span>
      <input className="mono" type="password" value={value.api_secret} spellCheck={false} autoComplete="new-password" placeholder="incolla il segreto"
        onChange={(event) => onChange({ ...value, api_secret: event.target.value })} />
      <small className="field-hint">Cifrato nel database. Dopo il salvataggio non si rivede.</small>
    </label>
    {exchange === "okx_eea" ? <label className="field-stack compact-field">
      <span>Passphrase</span>
      <input className="mono" type="password" value={value.passphrase ?? ""} spellCheck={false} autoComplete="new-password" placeholder="quella scelta creando la chiave"
        onChange={(event) => onChange({ ...value, passphrase: event.target.value })} />
    </label> : null}
    <p className="panel-note"><b>Solo chiavi in sola lettura.</b> Al salvataggio l'app chiede all'exchange i permessi della chiave e la rifiuta se può fare trading o prelievi. {exchange === "bybit_eu" ? "Senza IP autorizzato la chiave di Bybit scade dopo circa 90 giorni: te lo ricorda «Da fare» in testata." : ""}</p>
  </>;
}

function KeyPanel({ venue, onClose, onDone }: {
  venue: CryptoVenue;
  onClose: () => void;
  onDone: (message: string) => Promise<void>;
}) {
  const exchange = venue.exchange ?? venue.credential?.exchange ?? "bybit_eu";
  const [key, setKey] = useState<ExchangeKey>({ api_key: "", api_secret: "", passphrase: "" });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!key.api_key.trim() || !key.api_secret.trim()) { setError("Incolla la chiave API e il suo segreto."); return; }
    setSaving(true);
    setError("");
    try {
      await replaceCryptoKey(venue.id, cleanKey(key, exchange));
      await onDone(`Chiave di ${venue.name} sostituita.`);
    } catch (currentError) {
      setError(errorMessage(currentError));
      setSaving(false);
    }
  }

  return <SidePanel title={`Sostituisci la chiave di ${venue.name}`} onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit}>
      {venue.credential ? <p className="panel-note">Chiave attuale <span className="mono">{venue.credential.key_hint}</span>{venue.credential.expires_at ? `, scade il ${formatDate(venue.credential.expires_at.slice(0, 10))}` : ""}. Quella nuova la sostituisce; poi cancella la vecchia sull'exchange.</p> : null}
      <ExchangeKeyFields exchange={exchange} value={key} onChange={setKey} />
      {error ? <div className="error-banner">{error}</div> : null}
      <PanelFormActions submit="Sostituisci e leggi" disabled={saving} onCancel={onClose} />
    </form>
  </SidePanel>;
}

function AddressPanel({ venue, address, onClose, onDone }: {
  venue: CryptoVenue;
  address: CryptoAddress | null;
  onClose: () => void;
  onDone: (message: string, readNow: boolean) => Promise<void>;
}) {
  const family = address?.family ?? familyOf(venue) ?? "bitcoin";
  const [value, setValue] = useState("");
  const [accountType, setAccountType] = useState<AccountType>(address?.account_type ?? "native");
  const [networks, setNetworks] = useState<EvmNetworkId[]>((address?.networks as EvmNetworkId[] | undefined) ?? ["ethereum"]);
  const [label, setLabel] = useState(address?.label ?? "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      if (address) {
        await updateCryptoAddress(address.id, family === "bitcoin"
          ? { label: label.trim() || null, account_type: accountType }
          : family === "evm" ? { label: label.trim() || null, networks } : { label: label.trim() || null });
        const changed = family === "bitcoin" ? accountType !== address.account_type
          : family === "evm" && networks.some((network) => !address.networks.includes(network));
        await onDone("Indirizzo aggiornato.", changed);
      } else {
        await addCryptoAddress(venue.id, { family, ...addressInput(family, value, accountType, networks, label) });
        await onDone("Indirizzo aggiunto.", true);
      }
    } catch (currentError) {
      setError(errorMessage(currentError));
      setSaving(false);
    }
  }

  return <SidePanel title={address ? `Modifica ${address.label ?? shortAddress(address.display)}` : `Aggiungi a ${venue.name}`} onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit}>
      {address ? <p className="panel-note mono">{address.display}</p> : null}
      <AddressFields family={family} value={value} accountType={accountType} networks={networks} label={label} editing={Boolean(address)}
        onChange={(patch) => {
          if (patch.value !== undefined) setValue(patch.value);
          if (patch.accountType) setAccountType(patch.accountType);
          if (patch.networks) setNetworks(patch.networks);
          if (patch.label !== undefined) setLabel(patch.label);
        }} />
      {address && family === "bitcoin" ? <p className="panel-note">Cambiare il tipo di conto cambia gli indirizzi derivati: i saldi letti con il tipo di prima si cancellano e il conto si rilegge.</p> : null}
      {address && family === "evm" ? <p className="panel-note">Una rete tolta porta via i suoi saldi, anche quelli dei giorni passati.</p> : null}
      {error ? <div className="error-banner">{error}</div> : null}
      <PanelFormActions submit={address ? "Salva" : "Aggiungi e leggi"} disabled={saving} onCancel={onClose} />
    </form>
  </SidePanel>;
}

/** La catena che il nome di una venue manuale fa pensare: «Osmosis» → Cosmos. */
function guessFamily(name: string): Family {
  const text = name.toLowerCase();
  if (/cosmos|osmosis|crypto\.org|cronos pos|atom/.test(text)) return "cosmos";
  if (/solana|\bsol\b/.test(text)) return "solana";
  if (/bitcoin|\bbtc\b/.test(text)) return "bitcoin";
  return "evm";
}

interface SiblingPick { checked: boolean; venueId: string }

/** Collega un indirizzo a una venue manuale; per Cosmos propone le altre catene con la stessa chiave. */
function LinkPanel({ venue, venues, onClose, onDone }: {
  venue: CryptoVenue;
  venues: CryptoVenue[];
  onClose: () => void;
  onDone: (message: string, linked: { id: string; name: string; kind: "wallet" }[]) => Promise<void>;
}) {
  const [family, setFamily] = useState<Family>(() => guessFamily(venue.name));
  const [value, setValue] = useState("");
  const [accountType, setAccountType] = useState<AccountType>("native");
  const [networks, setNetworks] = useState<EvmNetworkId[]>(["ethereum"]);
  const [label, setLabel] = useState("");
  const [siblings, setSiblings] = useState<CosmosSiblings | null>(null);
  const [picks, setPicks] = useState<Record<string, SiblingPick>>({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const chain = family === "cosmos" ? cosmosChainOf(value) : null;

  useEffect(() => {
    setSiblings(null);
    if (!chain) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      getCosmosSiblings(value.trim(), controller.signal).then((found) => {
        setSiblings(found);
        setPicks(Object.fromEntries(found.siblings.map((row) => {
          const venueId = row.venue_id && row.venue_id !== venue.id ? row.venue_id : "";
          return [row.network, { checked: Boolean(venueId) && row.exists === true, venueId }];
        })));
      }).catch(() => setSiblings(null));
    }, 400);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [chain, value, venue.id]);

  const others = (siblings?.venues ?? []).filter((item) => item.id !== venue.id);
  const chosen = (siblings?.siblings ?? []).filter((row) => picks[row.network]?.checked && picks[row.network]?.venueId);
  const total = 1 + chosen.length;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!value.trim()) { setError(family === "bitcoin" ? "Incolla l'xpub del conto." : "Incolla l'indirizzo."); return; }
    setSaving(true);
    setError("");
    const linked: { id: string; name: string; kind: "wallet" }[] = [];
    try {
      await linkCryptoAddress(venue.id, { family, ...addressInput(family, value, accountType, networks, label) });
      linked.push({ id: venue.id, name: venue.name, kind: "wallet" });
      for (const row of chosen) {
        const target = venues.find((item) => item.id === picks[row.network].venueId);
        if (!target) continue;
        await linkCryptoAddress(target.id, { family: "cosmos", value: row.address, label: label.trim() || null });
        linked.push({ id: target.id, name: target.name, kind: "wallet" });
      }
      const names = linked.map((item) => item.name).join(", ");
      await onDone(linked.length === 1 ? `${names} è ora un wallet: i saldi si leggono dalla catena.` : `${names} sono ora wallet: i saldi si leggono dalle catene.`, linked);
    } catch (currentError) {
      setError(linked.length ? `${errorMessage(currentError)} Collegate: ${linked.map((item) => item.name).join(", ")}.` : errorMessage(currentError));
      setSaving(false);
    }
  }

  return <SidePanel title={`Collega un indirizzo a ${venue.name}`} onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit}>
      <div className="field-stack compact-field">
        <span>Catena</span>
        <SegmentedControl ariaLabel="Catena" value={family} onChange={(next) => setFamily(next as Family)}
          options={(Object.keys(FAMILY_LABELS) as Family[]).map((item) => ({ value: item, label: FAMILY_LABELS[item] }))} />
      </div>
      <AddressFields family={family} value={value} accountType={accountType} networks={networks} label={label} editing={false}
        onChange={(patch) => {
          if (patch.value !== undefined) setValue(patch.value);
          if (patch.accountType) setAccountType(patch.accountType);
          if (patch.networks) setNetworks(patch.networks);
          if (patch.label !== undefined) setLabel(patch.label);
        }} />
      {siblings?.siblings.length ? <fieldset className="same-key">
        <legend>Stessa chiave, altre catene</legend>
        {siblings.siblings.map((row) => {
          const pick = picks[row.network] ?? { checked: false, venueId: "" };
          return <div key={row.network} className="same-key-row">
            <label className="check-line">
              <input type="checkbox" checked={pick.checked} disabled={!others.length}
                onChange={(event) => setPicks((current) => ({ ...current, [row.network]: { ...pick, checked: event.target.checked } }))} />
              <span><b>{row.network_label}</b> <span className="mono muted">{shortAddress(row.address)}</span>
                <span className="sub">{row.exists === true ? "il conto esiste" : row.exists === false ? "conto vuoto: mai ricevuto niente" : "non verificato"}</span></span>
            </label>
            <select aria-label={`Venue per ${row.network_label}`} value={pick.venueId}
              onChange={(event) => setPicks((current) => ({ ...current, [row.network]: { checked: Boolean(event.target.value), venueId: event.target.value } }))}>
              <option value="">nessuna venue</option>
              {others.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </div>;
        })}
        <small className="field-hint">Stessi byte, altro prefisso. Vale per Keplr e per il Ledger con l&apos;app Cosmos; con l&apos;app Crypto.org del Ledger l&apos;indirizzo cro1 è un altro: togli la spunta e collegalo a parte. Si propongono le venue manuali in autocustodia con il nome della catena.</small>
      </fieldset> : null}
      <p className="panel-note"><b>{total === 1 ? "La venue diventa un wallet." : `Le ${total} venue diventano wallet.`}</b> Le operazioni del registro restano; i saldi dichiarati restano nella storia, e dalla prima lettura riuscita contano quelli letti. Il confronto con il registro, in Verifiche, dice subito se torna.</p>
      {error ? <div className="error-banner">{error}</div> : null}
      <PanelFormActions submit={total === 1 ? "Collega e leggi i saldi" : `Collega ${total} venue e leggi i saldi`} disabled={saving} onCancel={onClose} />
    </form>
  </SidePanel>;
}
