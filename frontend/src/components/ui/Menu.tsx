import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import Icon, { type IconName } from "./Icon";
import { usePopover } from "./usePopover";

export interface MenuItem {
  label: ReactNode;
  /** Un'azione oppure un collegamento: uno dei due. */
  onSelect?: () => void;
  to?: string;
  icon?: IconName;
  /** A destra, in piccolo: una scorciatoia, uno stato. */
  hint?: ReactNode;
  danger?: boolean;
  disabled?: boolean;
  /** Una riga sopra la voce: separa i gruppi. */
  separated?: boolean;
}

/** Scelta una voce, il focus torna al pulsante del menu (e da lì al pannello che la voce apre). */
function refocus(root: HTMLElement | null) {
  root?.querySelector<HTMLElement>("[aria-haspopup]")?.focus();
}

function MenuList({ items, close }: { items: MenuItem[]; close: () => void }) {
  return <div className="popover menu" role="menu">
    {items.map((item, index) => {
      const body = <>{item.icon ? <Icon name={item.icon} /> : null}<span>{item.label}</span>{item.hint ? <small>{item.hint}</small> : null}</>;
      const className = `menu-item${item.danger ? " menu-item-danger" : ""}`;
      return <div key={index} className={item.separated && index > 0 ? "menu-group" : undefined}>
        {item.to && !item.disabled
          ? <Link role="menuitem" className={className} to={item.to} onClick={close}>{body}</Link>
          : <button role="menuitem" type="button" className={className} disabled={item.disabled}
            onClick={() => { close(); item.onSelect?.(); }}>{body}</button>}
      </div>;
    })}
  </div>;
}

/** Il menu "⋯" di una riga o di una testata: le azioni rare dietro un pulsante. */
export function MoreMenu({ items, label = "Altre azioni", align = "right" }: {
  items: MenuItem[];
  label?: string;
  align?: "left" | "right";
}) {
  const { open, toggle, setOpen, rootRef } = usePopover<HTMLDivElement>();
  if (!items.length) return null;
  return <div className={`popover-root popover-${align}`} ref={rootRef}>
    <button type="button" className="icon-button" aria-label={label} title={label}
      aria-haspopup="true" aria-expanded={open} onClick={toggle}><Icon name="dots" /></button>
    {open ? <MenuList items={items} close={() => { setOpen(false); refocus(rootRef.current); }} /> : null}
  </div>;
}

/**
 * Un'azione principale con le sue varianti in un menu accanto: "Aggiorna prezzi"
 * e, nella freccia, prezzi attuali, storici, sottostanti, forza. Prende il posto
 * di tre pulsanti uguali in fila.
 */
export function SplitButton({ label, icon, onClick, disabled, items, primary = false, menuLabel }: {
  label: ReactNode;
  icon?: IconName;
  onClick: () => void;
  disabled?: boolean;
  items: MenuItem[];
  primary?: boolean;
  menuLabel?: string;
}) {
  const { open, toggle, setOpen, rootRef } = usePopover<HTMLDivElement>();
  return <div className="popover-root popover-right split-button" ref={rootRef}>
    <button type="button" className={primary ? "button button-primary" : "button"} disabled={disabled} onClick={onClick}>
      {icon ? <Icon name={icon} /> : null}{label}
    </button>
    <button type="button" className={primary ? "button button-primary" : "button"} disabled={disabled}
      aria-label={menuLabel ?? "Altre scelte"} aria-haspopup="true" aria-expanded={open} onClick={toggle}>
      <Icon name="chev" />
    </button>
    {open ? <MenuList items={items} close={() => { setOpen(false); refocus(rootRef.current); }} /> : null}
  </div>;
}

/** Un pulsante che apre soltanto un menu: "Nuovo ▾" con obiettivo, modello, benchmark. */
export function MenuButton({ label, icon, items, primary = false, align = "right" }: {
  label: ReactNode;
  icon?: IconName;
  items: MenuItem[];
  primary?: boolean;
  align?: "left" | "right";
}) {
  const { open, toggle, setOpen, rootRef } = usePopover<HTMLDivElement>();
  return <div className={`popover-root popover-${align}`} ref={rootRef}>
    <button type="button" className={primary ? "button button-primary" : "button"}
      aria-haspopup="true" aria-expanded={open} onClick={toggle}>
      {icon ? <Icon name={icon} /> : null}{label}<Icon name="chev" />
    </button>
    {open ? <MenuList items={items} close={() => { setOpen(false); refocus(rootRef.current); }} /> : null}
  </div>;
}

/**
 * Il titolo di una pagina che apre un menu: il progetto del Laboratorio con gli
 * altri progetti e "Nuovo progetto". Ha l'aspetto del titolo, con la freccia.
 */
export function TitleMenu({ label, items, menuLabel }: {
  label: ReactNode;
  items: MenuItem[];
  /** Il nome accessibile del pulsante, se il titolo da solo non basta. */
  menuLabel?: string;
}) {
  const { open, toggle, setOpen, rootRef } = usePopover<HTMLSpanElement>();
  return <span className="popover-root popover-left title-menu-root" ref={rootRef}>
    <button type="button" className="title-menu" aria-label={menuLabel} aria-haspopup="true" aria-expanded={open} onClick={toggle}>
      {label}<Icon name="chev" size={16} />
    </button>
    {open ? <MenuList items={items} close={() => { setOpen(false); refocus(rootRef.current); }} /> : null}
  </span>;
}
