import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router-dom";

import { listAccounts } from "../api/accounts";
import { listInstrumentCards } from "../api/instruments";
import { listPortfolios } from "../api/portfolios";
import { errorMessage } from "../lib/format";
import { instrumentTypeLabel } from "../lib/labels";
import type { AccountSummary } from "../types/wealth";
import type { PortfolioSummary } from "../types/portfolio";
import Icon from "./ui/Icon";

/**
 * Ricerca globale dalla navbar (Ctrl+K): schede per nome/ISIN/ticker (cerca il
 * backend), portafogli e conti per nome (liste corte, si filtrano qui). Ogni
 * risultato naviga al suo dettaglio: e' una scorciatoia, non una pagina.
 */
interface SearchEntry {
  key: string;
  group: string;
  label: string;
  detail: string;
  to: string;
}

const MIN_QUERY = 2;
const DEBOUNCE_MS = 250;

const PORTFOLIO_KIND_LABEL: Record<string, string> = {
  real: "Portafoglio reale",
  portfolio: "Modello",
  benchmark: "Benchmark"
};

function portfolioRoute(portfolio: PortfolioSummary): string {
  return portfolio.kind === "real"
    ? `/portfolios/real/${portfolio.id}`
    : `/models/${portfolio.id}`;
}

export default function GlobalSearch() {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [entries, setEntries] = useState<SearchEntry[]>([]);
  const [selected, setSelected] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const inputRef = useRef<HTMLInputElement | null>(null);
  // Portafogli e conti sono liste corte: una fetch per apertura, filtro locale.
  const staticRef = useRef<{ portfolios: PortfolioSummary[]; accounts: AccountSummary[] }>({
    portfolios: [],
    accounts: []
  });

  const close = useCallback(() => {
    setOpen(false);
    setQuery("");
    setEntries([]);
    setSelected(0);
    setError("");
  }, []);

  // Ctrl+K / Cmd+K da qualunque pagina; Esc chiude (gestito sull'overlay).
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setOpen((current) => !current);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  useEffect(() => {
    if (!open) return;
    inputRef.current?.focus();
    let cancelled = false;
    Promise.all([listPortfolios(), listAccounts()])
      .then(([portfolios, accounts]) => {
        if (cancelled) return;
        staticRef.current = {
          portfolios: portfolios.results,
          accounts: accounts.results
        };
      })
      .catch(() => {
        // Niente drama: la ricerca schede funziona lo stesso.
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const trimmed = query.trim();
    if (trimmed.length < MIN_QUERY) {
      setEntries([]);
      setSelected(0);
      setLoading(false);
      setError("");
      return;
    }
    setLoading(true);
    const timer = window.setTimeout(async () => {
      try {
        const cards = await listInstrumentCards({ query: trimmed, limit: 6 });
        const needle = trimmed.toLowerCase();
        const portfolios = staticRef.current.portfolios
          .filter((item) => item.name.toLowerCase().includes(needle))
          .slice(0, 5);
        const accounts = staticRef.current.accounts
          .filter((item) => item.name.toLowerCase().includes(needle))
          .slice(0, 5);
        setEntries([
          ...cards.results.map((card) => ({
            key: `card:${card.id}`,
            group: "Schede",
            label: card.name ?? card.primary_identifier,
            detail: [
              instrumentTypeLabel(card.instrument_type),
              card.canonical_symbol,
              card.isin
            ]
              .filter(Boolean)
              .join(" · "),
            to: `/instruments/${card.id}`
          })),
          ...portfolios.map((portfolio) => ({
            key: `portfolio:${portfolio.id}`,
            group: "Portafogli",
            label: portfolio.name,
            detail: PORTFOLIO_KIND_LABEL[portfolio.kind] ?? "Portafoglio",
            to: portfolioRoute(portfolio)
          })),
          ...accounts.map((account) => ({
            key: `account:${account.id}`,
            group: "Conti",
            label: account.name,
            detail: `Conto · ${account.currency}`,
            to: `/accounts/${account.id}`
          }))
        ]);
        setSelected(0);
        setError("");
      } catch (currentError) {
        setError(errorMessage(currentError));
      } finally {
        setLoading(false);
      }
    }, DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [open, query]);

  function go(entry: SearchEntry) {
    close();
    navigate(entry.to);
  }

  function onInputKeyDown(event: React.KeyboardEvent) {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setSelected((current) => Math.min(current + 1, entries.length - 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setSelected((current) => Math.max(current - 1, 0));
    } else if (event.key === "Enter" && entries[selected]) {
      event.preventDefault();
      go(entries[selected]);
    } else if (event.key === "Escape") {
      close();
    }
  }

  const groups = useMemo(
    () => [...new Set(entries.map((entry) => entry.group))],
    [entries]
  );

  return (
    <>
      <button
        className="global-search-trigger"
        type="button"
        title="Cerca schede, portafogli e conti (Ctrl+K)"
        onClick={() => setOpen(true)}
      >
        <Icon name="search" size={14} />
        <span>Cerca strumenti, portafogli, conti</span>
        <kbd>Ctrl K</kbd>
      </button>

      {/* Portal su body: il trigger vive nella testata, ma l'overlay no — le
          regole della testata vestirebbero ogni risultato da voce di menu, e la
          palette deve vestirsi da sola. */}
      {open
        ? createPortal(
        <div className="search-overlay" onClick={close}>
          <div
            className="search-palette"
            role="dialog"
            aria-modal="true"
            aria-label="Ricerca globale"
            onClick={(event) => event.stopPropagation()}
          >
            <input
              ref={inputRef}
              type="text"
              placeholder="Cerca schede (nome, ISIN, ticker), portafogli e conti…"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={onInputKeyDown}
              aria-label="Cosa stai cercando?"
            />
            {error ? <div className="search-hint">{error}</div> : null}
            {!error && query.trim().length < MIN_QUERY ? (
              <div className="search-hint">
                Digita almeno {MIN_QUERY} caratteri. Invio apre il risultato
                selezionato, le frecce scorrono.
              </div>
            ) : null}
            {!error && query.trim().length >= MIN_QUERY && !entries.length && !loading ? (
              <div className="search-hint">Nessun risultato per "{query.trim()}".</div>
            ) : null}
            {groups.map((group) => (
              <div key={group}>
                <div className="search-group-label">{group}</div>
                <ul className="search-results">
                  {entries
                    .filter((entry) => entry.group === group)
                    .map((entry) => {
                      const index = entries.indexOf(entry);
                      return (
                        <li key={entry.key}>
                          <button
                            type="button"
                            className={
                              index === selected
                                ? "search-result-item selected"
                                : "search-result-item"
                            }
                            // onMouseMove, non onMouseEnter: un risultato che
                            // compare sotto il cursore fermo non deve rubare la
                            // selezione a chi sta navigando con le frecce.
                            onMouseMove={() => setSelected(index)}
                            onClick={() => go(entry)}
                          >
                            <span className="search-result-label">{entry.label}</span>
                            {entry.detail ? (
                              <span className="search-result-detail">{entry.detail}</span>
                            ) : null}
                          </button>
                        </li>
                      );
                    })}
                </ul>
              </div>
            ))}
          </div>
        </div>,
            document.body
          )
        : null}
    </>
  );
}
