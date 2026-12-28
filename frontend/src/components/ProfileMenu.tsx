import { useState } from "react";
import { NavLink, useNavigate } from "react-router-dom";

import { useAuth } from "../auth/AuthContext";
import { useHistory } from "../history/HistoryProvider";
import type { AuthUser } from "../types/auth";
import ThemeToggle from "./ThemeToggle";
import Icon from "./ui/Icon";
import { usePopover } from "./ui/usePopover";
import { useWhatsNew } from "./WhatsNew";

export const profileLabel = (profile: AuthUser) => profile.display_name || profile.username;

/** Le iniziali di nome e cognome (o le prime due lettere dello username). */
export function initials(profile: AuthUser): string {
  const words = profileLabel(profile).trim().split(/\s+/).filter(Boolean);
  const letters = words.length > 1 ? words[0][0] + words[words.length - 1][0] : (words[0] ?? "?").slice(0, 2);
  return letters.toUpperCase();
}

/**
 * Il menu del profilo: raccoglie le voci di servizio che prima occupavano la
 * seconda riga della testata. In cima "Lavori per", con le persone gestite:
 * cambiare profilo cambia il proprietario dei dati di tutte le pagine, quindi
 * si riparte dal Patrimonio. Mentre si lavora per un altro l'avatar prende le
 * sue iniziali su fondo ambra.
 */
export default function ProfileMenu() {
  const { user, isAdmin, actingAs, managedProfiles, actAs, logout } = useAuth();
  const history = useHistory();
  const showNews = useWhatsNew();
  const navigate = useNavigate();
  const { open, toggle, setOpen, rootRef } = usePopover<HTMLDivElement>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!user) return null;
  const shown = actingAs ?? user;

  const change = async (id: string | null) => {
    if ((actingAs?.id ?? null) === id) return;
    setBusy(true);
    setError("");
    try {
      await actAs(id);
      setOpen(false);
      navigate("/wealth");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Cambio profilo non riuscito.");
    } finally {
      setBusy(false);
    }
  };
  const close = () => setOpen(false);
  const item = (to: string, icon: Parameters<typeof Icon>[0]["name"], label: string) =>
    <NavLink role="menuitem" to={to} className={({ isActive }) => `menu-item${isActive ? " active" : ""}`} onClick={close}>
      <Icon name={icon} /><span>{label}</span>
    </NavLink>;

  return <div className="popover-root" ref={rootRef}>
    <button type="button" className="avatar-button" aria-haspopup="true" aria-expanded={open} onClick={toggle}
      aria-label={`Menu del profilo: ${profileLabel(user)}${actingAs ? `, lavori per ${profileLabel(actingAs)}` : ""}`}>
      <span className={`avatar${actingAs ? " avatar-acting" : ""}`} aria-hidden="true">{initials(shown)}</span>
      <Icon name="chev" size={14} />
    </button>
    {open ? <div className="popover menu profile-menu" role="menu" aria-label="Menu del profilo">
      <div className="menu-who"><strong>{profileLabel(user)}</strong><small>{user.username} · {user.role === "admin" ? "amministratore" : "utente"}</small></div>
      {isAdmin && managedProfiles.length ? <>
        <span className="menu-label">Lavori per</span>
        <div role="radiogroup" aria-label="Lavori per">
          <button type="button" role="radio" className="menu-radio" aria-checked={!actingAs} disabled={busy} onClick={() => void change(null)}>
            <span className="avatar avatar-small" aria-hidden="true">{initials(user)}</span>I miei dati
          </button>
          {managedProfiles.map((profile) => <button type="button" role="radio" key={profile.id} className="menu-radio"
            aria-checked={actingAs?.id === profile.id} disabled={busy} onClick={() => void change(profile.id)}>
            <span className="avatar avatar-small avatar-acting" aria-hidden="true">{initials(profile)}</span>{profileLabel(profile)}<small>gestito</small>
          </button>)}
        </div>
        {error ? <p className="menu-error" role="alert">{error}</p> : null}
      </> : null}
      <div className="menu-group">
        <button type="button" role="menuitem" className="menu-item" onClick={() => { close(); history.open(); }}>
          <Icon name="history" /><span>Cronologia</span><small>Ctrl Z</small>
        </button>
        {isAdmin ? item("/automation", "refresh", "Automazioni") : null}
        {isAdmin ? item("/diagnostics", "pulse", "Diagnostica") : null}
        {isAdmin ? item("/users", "users", "Utenti e profili") : null}
        {item("/guide", "book", "Guida")}
        <button type="button" role="menuitem" className="menu-item" onClick={() => { close(); showNews(); }}>
          <Icon name="spark" /><span>Novità</span><small>{__APP_VERSION__}</small>
        </button>
        {item("/account", "user", "Il tuo profilo")}
      </div>
      <div className="menu-group menu-row"><span>Tema</span><ThemeToggle /></div>
      <div className="menu-group">
        <button type="button" role="menuitem" className="menu-item" onClick={() => { close(); void logout(); }}>
          <Icon name="logout" /><span>Esci</span>
        </button>
      </div>
    </div> : null}
  </div>;
}

/** Sempre in vista mentre si lavora per un altro: un acquisto registrato sul
 * profilo sbagliato è un errore che non si vede finché non fa danni. */
export function ActingStrip() {
  const { actingAs, actAs } = useAuth();
  const navigate = useNavigate();
  if (!actingAs) return null;
  return <div className="acting-strip full-bleed" role="status">
    <span className="avatar avatar-acting" aria-hidden="true">{initials(actingAs)}</span>
    <span>Stai lavorando per <strong>{profileLabel(actingAs)}</strong>: conti, portafogli e modelli sono i suoi.</span>
    <button type="button" className="button" onClick={() => void actAs(null).then(() => navigate("/wealth"))}>Torna ai miei dati</button>
  </div>;
}
