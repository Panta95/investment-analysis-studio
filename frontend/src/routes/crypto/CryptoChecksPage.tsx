import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import {
  getCryptoChecks, getCryptoReconcile, ignoreCryptoToken, linkCryptoToken, listCryptoAssets, readCryptoBalances, recognizeCryptoToken, setCryptoAlias
} from "../../api/crypto";
import { useAuth } from "../../auth/AuthContext";
import PageSkeleton from "../../components/PageSkeleton";
import Icon from "../../components/ui/Icon";
import { Card, PageHead } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import WarnStrip from "../../components/ui/WarnStrip";
import { MISSING, errorMessage, formatDateTime } from "../../lib/format";
import type { ChainReadDetail, CheckRead, CryptoAsset, CryptoChecks, EvmReadDetail, ExchangeCheck, Reconcile, UnknownTicker, UnknownToken } from "../../types/crypto";
import { ACCOUNT_LABELS, formatBlock, formatQuantity, shortAddress } from "./common";
import ReconcileCard from "./ReconcileCard";

function readNote(row: CheckRead): string {
  if (row.status === "never") return "mai letta: usa «Verifica saldi»";
  if (row.status === "error") {
    return `${row.message ?? row.error_code ?? "errore"} · ${row.ok_at ? `resta il saldo del ${formatDateTime(row.ok_at)}` : "nessun saldo letto finora"}`;
  }
  if (row.message) return row.message;
  if (row.network === "bitcoin") {
    const detail = row.detail as { used?: number; scanned?: number } | null;
    return detail ? `${detail.used === 1 ? "1 indirizzo usato" : `${detail.used} indirizzi usati`}, ${detail.scanned} letti` : "";
  }
  const detail = row.detail as (EvmReadDetail | ChainReadDetail) | null;
  if (!detail) return "";
  const parts = [];
  if ("discovery" in detail) {
    if (detail.discovery.status === "ok") parts.push(`token cercati con ${detail.discovery.provider}`);
    if (detail.discovery.status === "unavailable") parts.push("nessun indicizzatore: solo moneta della rete e asset in anagrafica");
  } else if ("tokens" in detail) {
    parts.push("SPL Token e Token-2022");
  } else if (detail.registry === "ok") {
    parts.push("token dal chain-registry");
  }
  if (detail.unrecognized) parts.push(`${detail.unrecognized} da riconoscere`);
  return parts.join(" · ");
}

function exchangeNote(row: ExchangeCheck): string {
  if (row.status === "never") return "mai letto: usa «Verifica saldi»";
  if (row.status === "error") {
    return `${row.message ?? row.error_code ?? "errore"} · ${row.ok_at ? `resta il saldo del ${formatDateTime(row.ok_at)}` : "nessun saldo letto finora"}`;
  }
  const parts = [];
  if (row.detail?.accounts.length) parts.push(`conti: ${row.detail.accounts.map((account) => ACCOUNT_LABELS[account] ?? account).join(", ")}`);
  if (row.detail?.unrecognized.length) parts.push(`${row.detail.unrecognized.length} ticker da riconoscere`);
  if (row.expires_in_days != null) parts.push(row.expires_in_days < 0 ? "chiave scaduta" : `chiave valida ancora ${row.expires_in_days} giorni`);
  return parts.join(" · ");
}

export default function CryptoChecksPage() {
  const { isAdmin } = useAuth();
  const [checks, setChecks] = useState<CryptoChecks | null>(null);
  const [reconcile, setReconcile] = useState<Reconcile | null>(null);
  const [assets, setAssets] = useState<CryptoAsset[]>([]);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [reading, setReading] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [showIgnored, setShowIgnored] = useState(false);
  const sequence = useRef(0);

  const load = useCallback(async () => {
    const ticket = ++sequence.current;
    try {
      const [payload, registry, compared] = await Promise.all([getCryptoChecks(), listCryptoAssets(), getCryptoReconcile()]);
      if (ticket !== sequence.current) return;
      setChecks(payload);
      setReconcile(compared);
      setAssets(registry.results.filter((asset) => asset.kind !== "fiat"));
      setError("");
    } catch (currentError) {
      if (ticket === sequence.current) setError(errorMessage(currentError));
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function readAll() {
    setReading(true);
    setError("");
    setMessage("Lettura in corso: un conto Bitcoin può chiedere fino a un minuto.");
    try {
      const report = await readCryptoBalances(null);
      setMessage(report.failed
        ? `${report.failed} ${report.failed === 1 ? "lettura fallita" : "letture fallite"} su ${report.reads.length}: resta il saldo dell'ultima lettura riuscita.`
        : `${report.ok} ${report.ok === 1 ? "lettura riuscita" : "letture riuscite"}.`);
      await load();
    } catch (currentError) {
      setMessage("");
      setError(errorMessage(currentError));
    } finally {
      setReading(false);
    }
  }

  /** Un'azione su una riga: `key` la segna occupata finché non finisce. */
  async function act(key: string, action: () => Promise<string>) {
    setBusy(key);
    setError("");
    try {
      setMessage(await action());
      await load();
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setBusy(null);
    }
  }

  if (!checks) {
    return <main className="workspace-page">{error ? <div className="error-banner">{error}</div> : <PageSkeleton tiles={0} rows={6} />}</main>;
  }

  const failed = checks.reads.filter((row) => row.status === "error" && !row.archived);
  const failedExchanges = checks.exchanges.filter((row) => row.status === "error" && !row.archived);
  const lastAttempt = [...checks.reads, ...checks.exchanges].map((row) => row.attempted_at ?? "").sort().at(-1);
  const readable = checks.reads.length + checks.exchanges.length;
  // Briciole: senza id CoinGecko, quindi senza prezzo, e sotto un centesimo di unità o con
  // decimali ignoti (token Cosmos fuori dal chain-registry). Una riga sola, da ignorare in blocco.
  const crumbs = checks.tokens.filter((token) => !token.coingecko_id && !token.spam && token.quantity != null
    && (token.raw_quantity || Number(token.quantity) < 0.01));

  return <main className="workspace-page crypto-page">
    <section className="page-section">
      <div className="page-band full-bleed">
        <PageHead eyebrow="Cripto" title="Verifiche"
          actions={<>
            {lastAttempt ? <span className="muted small">Ultima verifica il {formatDateTime(lastAttempt)}</span> : null}
            <button type="button" className="button button-primary" disabled={reading || !readable} onClick={() => void readAll()}>
              <Icon name="refresh" />{reading ? "Lettura in corso…" : "Verifica saldi"}
            </button>
          </>} />
      </div>
      {error ? <div className="error-banner">{error}</div> : null}
      {message ? <div className="status-banner" role="status">{message}</div> : null}
      <WarnStrip items={[
        ...failedExchanges.map((row) => `${row.venue_name}: ${exchangeNote(row)}.`),
        ...failed.map((row) => `${row.venue_name} · ${row.network_label}: ${readNote(row)}.`)
      ]} />

      {reconcile ? <ReconcileCard data={reconcile} onMessage={setMessage}
        onChanged={(next) => { if (next) setReconcile(next); else void load(); }} /> : null}

      <Card title="Esito delle letture" aside={readable ? `${readable} letture, ${failed.length + failedExchanges.length} fallite` : undefined}>
        {readable ? <div className="table-wrap"><table className="data-table compact-table reads-table">
          <thead><tr><th>Venue e indirizzo</th><th>Rete</th><th>Fornitore</th><th>Esito</th><th className="num">Blocco</th><th>Ora</th><th>Nota</th></tr></thead>
          <tbody>{checks.exchanges.map((row) => <tr key={row.venue_id}>
            <td><b>{row.venue_name}</b><span className="sub mono">chiave {row.key_hint ?? MISSING}</span></td>
            <td>{MISSING}</td>
            <td>{row.exchange_label ?? MISSING}<span className="sub">API in sola lettura</span></td>
            <td>{row.status === "ok" ? <Pill tone="measured">riuscita</Pill> : row.status === "error" ? <Pill tone="estimate">fallita</Pill> : <Pill tone="neutral">mai letta</Pill>}</td>
            <td className="num">{MISSING}</td>
            <td>{row.attempted_at ? formatDateTime(row.attempted_at) : MISSING}</td>
            <td className="small">{exchangeNote(row)}</td>
          </tr>)}{checks.reads.map((row) => <tr key={`${row.address.id}:${row.network}`}>
            <td><b>{row.venue_name}</b><span className="sub mono">{row.address.label ? `${row.address.label} · ` : ""}{row.network === "bitcoin" ? row.address.display : shortAddress(row.address.display)}</span></td>
            <td>{row.network_label}</td>
            <td>{row.provider ?? MISSING}{row.indexer && row.network !== "bitcoin" ? <span className="sub">token: {row.indexer}</span> : null}</td>
            <td>{row.status === "ok" ? <Pill tone="measured">riuscita</Pill> : row.status === "error" ? <Pill tone="estimate">fallita</Pill> : <Pill tone="neutral">mai letta</Pill>}</td>
            <td className="num figure">{formatBlock(row.block)}</td>
            <td>{row.attempted_at ? formatDateTime(row.attempted_at) : MISSING}</td>
            <td className="small">{readNote(row)}</td>
          </tr>)}</tbody>
        </table></div> : <p>Niente da leggere. Aggiungi l'xpub di un conto Bitcoin, un indirizzo EVM, Solana o Cosmos, o la chiave di un exchange in <Link to="/crypto/venues">Wallet ed exchange</Link>.</p>}
        <p className="card-note">Un fornitore che non risponde è un errore della lettura, non un saldo a zero: resta valida la fotografia precedente, che invecchia.</p>
      </Card>

      {checks.tickers.length ? <Card title="Ticker degli exchange da riconoscere" aside="esclusi dal valore">
        <div className="table-wrap"><table className="data-table compact-table">
          <thead><tr><th>Ticker come lo chiama l'exchange</th><th>Exchange</th><th className="num">Quantità</th><th aria-hidden="true" /></tr></thead>
          <tbody>{checks.tickers.map((ticker) => {
            const key = `${ticker.source}:${ticker.ticker}`;
            return <TickerRow key={key} ticker={ticker} assets={assets} busy={busy === key}
              onLink={(assetId) => void act(key, async () => {
                await setCryptoAlias(ticker.source, ticker.ticker, assetId);
                const asset = assets.find((item) => item.id === assetId);
                return `${ticker.ticker} su ${ticker.source_label} ora è ${asset?.symbol ?? "l'asset scelto"}: entra nel valore.`;
              })} />;
          })}</tbody>
        </table></div>
        <p className="card-note">Un ticker non è un'identità: l'app riconosce da sola solo l'euro, il dollaro e i simboli che un solo asset dell'anagrafica porta. Se l'asset non c'è, aggiungilo prima in <Link to="/crypto/assets">Asset e prezzi</Link>. L'associazione vale per tutti gli utenti{isAdmin ? "" : "; cambiarla dopo spetta all'amministratore"}.</p>
      </Card> : null}

      <Card title="Token da riconoscere" aside={<>
        esclusi dal valore{checks.ignored.length ? <> · <button type="button" className="link-action" onClick={() => setShowIgnored((value) => !value)}>
          {showIgnored ? "nascondi gli ignorati" : `${checks.ignored.length} ignorati`}</button></> : null}
      </>}>
        {checks.tokens.length || showIgnored ? <div className="table-wrap"><table className="data-table compact-table">
          <thead><tr><th>Token come lo chiama la catena</th><th>Rete</th><th>Contratto o denominazione</th><th className="num">Quantità</th><th>Proposta</th><th aria-hidden="true" /></tr></thead>
          <tbody>{crumbs.length > 1 ? <tr className="crumbs-row">
            <td><b>{crumbs.length} token in quantità minime o ignote</b><span className="sub">{[...new Set(crumbs.map((token) => token.symbol ?? shortAddress(token.contract)))].slice(0, 6).join(", ")}{crumbs.length > 6 ? "…" : ""}</span></td>
            <td>{[...new Set(crumbs.map((token) => token.network_label))].join(", ")}</td>
            <td className="muted">{MISSING}</td>
            <td className="num">meno di 0,01<span className="sub">o grezza</span></td>
            <td><Pill tone="neutral">senza prezzo</Pill></td>
            <td className="num"><button type="button" className="button" disabled={busy === "crumbs"} onClick={() => void act("crumbs", async () => {
              for (const token of crumbs) await ignoreCryptoToken(token.network, token.contract, true);
              return `${crumbs.length} token senza prezzo ignorati.`;
            })}>Ignora tutti</button></td>
          </tr> : null}{[...checks.tokens.filter((token) => crumbs.length < 2 || !crumbs.includes(token)), ...(showIgnored ? checks.ignored : [])].map((token) => {
            const key = `${token.network}:${token.contract}`;
            return <TokenRow key={key} token={token} assets={assets} isAdmin={isAdmin} busy={busy === key}
              onRecognize={() => void act(key, async () => {
                const result = await recognizeCryptoToken(token.network, token.contract);
                return `${result.asset.symbol} ${result.created ? "aggiunto all'anagrafica" : "riconosciuto"}: entra nel valore.`;
              })}
              onLink={(assetId) => void act(key, async () => {
                const asset = await linkCryptoToken(token.network, token.contract, assetId);
                return `Il contratto su ${token.network_label} ora è ${asset.symbol}: entra nel valore.`;
              })}
              onIgnore={(ignored) => void act(key, async () => {
                await ignoreCryptoToken(token.network, token.contract, ignored);
                return ignored ? `${token.symbol ?? "Token"} ignorato.` : `${token.symbol ?? "Token"} torna da riconoscere.`;
              })} />;
          })}</tbody>
        </table></div> : <p className="muted">Nessun token da riconoscere.</p>}
        <p className="card-note">Un token Cosmos si riconosce dalla denominazione intera (l'hash IBC dipende dal canale da cui arriva): il nome «via transfer/…» dice da dove viene, non chi è. Restano fuori dal valore finché non li aggiungi o li ignori. I nomi con un indirizzo web o un invito a «riscattare» sono quasi sempre spam: non aprire quei siti. Un token «bridged» (lo stesso asset su un'altra rete, con un altro id su CoinGecko) si associa all'asset che già hai{isAdmin ? "" : ": lo fa l'amministratore"}.</p>
      </Card>
    </section>
  </main>;
}

function TokenRow({ token, assets, isAdmin, busy, onRecognize, onLink, onIgnore }: {
  token: UnknownToken;
  assets: CryptoAsset[];
  isAdmin: boolean;
  busy: boolean;
  onRecognize: () => void;
  onLink: (assetId: string) => void;
  onIgnore: (ignored: boolean) => void;
}) {
  const [linkTo, setLinkTo] = useState("");
  const title = token.symbol ?? "senza simbolo";
  return <tr>
    <td><div className="asset-cell">
      <span className="asset-badge" aria-hidden="true" style={{ width: 24, height: 24 }}>{token.spam ? "?" : (token.symbol ?? "?").slice(0, 4)}</span>
      <span><b>{title}</b><span className="sub">{[token.name && token.name !== token.symbol ? token.name : null, `in ${[...new Set(token.where.map((item) => item.venue_name))].join(", ")}`].filter(Boolean).join(" · ")}</span></span>
    </div></td>
    <td>{token.network_label}</td>
    <td className="mono" title={token.contract}>{shortAddress(token.contract)}</td>
    <td className="num figure" title={token.quantity ?? undefined}>{token.quantity == null ? "non letto"
      : token.raw_quantity ? <>{formatQuantity(token.quantity)}<span className="sub">grezza: decimali ignoti</span></> : formatQuantity(token.quantity)}</td>
    <td>{token.ignored ? <Pill tone="neutral">ignorato</Pill>
      : token.spam ? <Pill tone="estimate">probabile spam</Pill>
      : token.coingecko_id ? <Pill tone="measured">su CoinGecko: {token.coingecko_id}</Pill>
      : token.looked_up ? <Pill tone="neutral">sconosciuto a CoinGecko</Pill>
      : <span className="muted">{MISSING}</span>}</td>
    <td className="num"><span className="token-actions">
      {token.ignored ? <button type="button" className="button" disabled={busy} onClick={() => onIgnore(false)}>Ripristina</button> : <>
        {token.coingecko_id && !token.spam ? <button type="button" className="button" disabled={busy} onClick={onRecognize}>
          {token.asset_id ? "Riconosci" : "Aggiungi all'anagrafica"}</button> : null}
        {isAdmin && !token.spam && assets.length ? <>
          <select aria-label={`Associa ${title} a un asset`} value={linkTo} onChange={(event) => setLinkTo(event.target.value)}>
            <option value="">Associa a…</option>
            {assets.map((asset) => <option key={asset.id} value={asset.id}>{asset.symbol} · {asset.name}</option>)}
          </select>
          {linkTo ? <button type="button" className="button" disabled={busy} onClick={() => onLink(linkTo)}>Associa</button> : null}
        </> : null}
        <button type="button" className={`button${token.spam ? " button-primary" : ""}`} disabled={busy} onClick={() => onIgnore(true)}>Ignora</button>
      </>}
    </span></td>
  </tr>;
}

function TickerRow({ ticker, assets, busy, onLink }: {
  ticker: UnknownTicker;
  assets: CryptoAsset[];
  busy: boolean;
  onLink: (assetId: string) => void;
}) {
  const [linkTo, setLinkTo] = useState(() =>
    assets.find((asset) => asset.symbol.toUpperCase() === ticker.ticker)?.id ?? "");
  return <tr>
    <td><div className="asset-cell">
      <span className="asset-badge" aria-hidden="true" style={{ width: 24, height: 24 }}>{ticker.ticker.slice(0, 4)}</span>
      <span><b>{ticker.ticker}</b><span className="sub">in {[...new Set(ticker.where.map((item) => item.venue_name))].join(", ")}</span></span>
    </div></td>
    <td>{ticker.source_label}</td>
    <td className="num figure" title={ticker.quantity}>{formatQuantity(ticker.quantity)}</td>
    <td className="num"><span className="token-actions">
      {assets.length ? <>
        <select aria-label={`Associa ${ticker.ticker} a un asset`} value={linkTo} onChange={(event) => setLinkTo(event.target.value)}>
          <option value="">Associa a…</option>
          {assets.map((asset) => <option key={asset.id} value={asset.id}>{asset.symbol} · {asset.name}</option>)}
        </select>
        <button type="button" className="button" disabled={busy || !linkTo} onClick={() => onLink(linkTo)}>Associa</button>
      </> : <Link to="/crypto/assets">Aggiungi l'asset</Link>}
    </span></td>
  </tr>;
}
