import { useHistoryVersion } from "../history/HistoryProvider";
import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";

import { getReminders } from "../api/admin";
import { MARKET_DATA_REFRESHED } from "../hooks/useRefresh";
import type { ReminderItem } from "../types/reminders";
import Icon from "./ui/Icon";

/** Oltre quest'età una navigazione rilegge i promemoria: prezzi e composizioni
 *  invecchiano anche senza modifiche, ma non da una pagina all'altra. */
const RELOAD_AFTER_MS = 5 * 60_000;

/**
 * Il pallino in testata: cedole e interessi da registrare, prezzi fermi.
 * La app sapeva già tutto ma lo diceva solo dentro le pagine giuste; qui lo
 * dice a chi apre la app, ovunque si trovi. Con zero cose da fare sparisce:
 * un contatore a zero sempre visibile sarebbe solo rumore.
 */
export default function ReminderBadge() {
  const [items, setItems] = useState<ReminderItem[]>([]);
  const [total, setTotal] = useState(0);
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const location = useLocation();
  const historyVersion = useHistoryVersion();
  const [reload, setReload] = useState(0);
  const loadedAt = useRef(0);

  // Si ricarica dopo ogni modifica registrata e dopo un aggiornamento dei
  // prezzi: registrata una cedola, il pallino deve scendere da solo. Non a
  // ogni cambio pagina: il calcolo attraversa tutti i portafogli e gli
  // zainetti, e fra due pagine non cambia niente.
  useEffect(() => {
    let cancelled = false;
    loadedAt.current = Date.now();
    getReminders()
      .then((response) => {
        if (cancelled) return;
        setItems(response.results);
        setTotal(response.total);
      })
      .catch(() => {
        // La testata non è il posto per un errore: alla prossima occasione
        // si riprova, e le pagine dicono comunque le stesse cose.
        if (!cancelled) {
          loadedAt.current = 0;
          setItems([]);
          setTotal(0);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [reload, historyVersion]);

  useEffect(() => {
    setOpen(false);
    if (Date.now() - loadedAt.current > RELOAD_AFTER_MS) setReload((value) => value + 1);
  }, [location.pathname]);

  useEffect(() => {
    const refresh = () => setReload((value) => value + 1);
    window.addEventListener(MARKET_DATA_REFRESHED, refresh);
    return () => window.removeEventListener(MARKET_DATA_REFRESHED, refresh);
  }, []);

  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: PointerEvent) {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setOpen(false);
    }
    window.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  if (!total) return null;

  const groups = REMINDER_GROUPS
    .map(([label, kinds]) => [label, items.filter((item) => kinds.includes(item.kind))] as const)
    .filter(([, list]) => list.length);
  return (
    <div className="popover-root reminder-badge" ref={rootRef}>
      <button
        type="button"
        className="todo-button"
        aria-expanded={open}
        aria-haspopup="true"
        title="Cose da fare"
        onClick={() => setOpen((current) => !current)}
      >
        Da fare <span className="count-badge">{total}</span>
      </button>
      {open ? (
        <div className="popover todo-popover" role="menu">
          {groups.map(([label, list], index) => (
            <div key={label} className={index ? "menu-group" : undefined}>
              <span className="menu-label">{label} · {list.reduce((sum, item) => sum + item.count, 0)}</span>
              {list.map((item) => (
                <Link
                  key={`${item.kind}-${item.card_id ?? item.portfolio_id ?? item.account_id ?? item.venue_id}`}
                  className="todo-item"
                  role="menuitem"
                  to={reminderTarget(item)}
                >
                  <Icon name="warn" size={14} />
                  <span>{item.message}<small>{item.portfolio_name ?? item.account_name ?? item.venue_name}</small></span>
                </Link>
              ))}
            </div>
          ))}
          <p className="popover-note menu-group">Le cose da fare di ogni portafoglio stanno anche nelle card dei Portafogli.</p>
        </div>
      ) : null}
    </div>
  );
}

/** I gruppi del riquadro: prima ciò che si registra, poi i dati da aggiornare. */
const REMINDER_GROUPS: Array<[string, ReminderItem["kind"][]]> = [
  ["Da registrare", ["coupon", "interest"]],
  ["Prezzi e composizioni", ["stale_prices", "stale_holdings"]],
  ["Fiscalità", ["tax"]],
  ["Cripto", ["crypto"]],
  ["Amministrazione", ["backup"]]
];

function reminderTarget(item: ReminderItem): string {
  if (item.kind === "tax") return `/instruments/${item.card_id}?view=tax`;
  if (item.kind === "backup") return "/users?tab=backup";
  if (item.kind === "crypto") return `/crypto/venues?venue=${encodeURIComponent(item.venue_id ?? "")}`;
  if (item.kind === "interest") return `/accounts/${item.account_id}`;
  // Le cedole si registrano dalla tab Operazioni; i prezzi si aggiornano
  // dalla pagina del portafoglio (il pulsante sta in testata, su ogni tab).
  if (item.kind === "coupon") {
    return `/portfolios/real/${item.portfolio_id}?tab=transactions`;
  }
  return `/portfolios/real/${item.portfolio_id}`;
}
