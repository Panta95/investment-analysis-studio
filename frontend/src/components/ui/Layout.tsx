import type { CSSProperties, ReactNode } from "react";
import { Link } from "react-router-dom";

import { useReturnTrail } from "../../navigation/ReturnTrail";
import Icon from "./Icon";

/**
 * La testata di una pagina: occhiello, titolo con le sue pillole e, sulla sua
 * stessa riga, le azioni a destra; sotto, una riga di dati. Con `back` diventa la testata di un dettaglio
 * (portafoglio, conto, strumento), con il ritorno all'elenco sopra il titolo.
 * Se si è arrivati da un'altra pagina con un link, sopra il titolo c'è anche
 * "Torna a …", che riapre la pagina di partenza com'era.
 */
export function PageHead({ eyebrow, title, badges, meta, actions, back, help, leading }: {
  eyebrow?: ReactNode;
  /** Prima del titolo, a sinistra: l'avatar di un profilo. */
  leading?: ReactNode;
  title: ReactNode;
  badges?: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
  back?: { to: string; label: string };
  help?: ReactNode;
}) {
  const { origin, prepareReturn } = useReturnTrail();
  // Arrivati dall'elenco a cui porta già il ritorno fisso: un solo link, che
  // però riapre l'elenco con i filtri e lo scorrimento lasciati.
  const backIsOrigin = Boolean(back && origin && origin.pathname === back.to.split(/[?#]/)[0]);
  const returnLink = origin && !backIsOrigin
    ? <Link className="page-back page-return" to={origin.path} onClick={prepareReturn} title={`Torna a ${origin.label}`}>
      <Icon name="left" size={14} />Torna a {origin.label}
    </Link>
    : null;
  const backLink = back
    ? backIsOrigin && origin
      ? <Link className="page-back" to={origin.path} onClick={prepareReturn}><Icon name="left" size={14} />{back.label}</Link>
      : <Link className="page-back" to={back.to}><Icon name="left" size={14} />{back.label}</Link>
    : null;
  const titleBlock = <div className="page-head-title">
    {returnLink && backLink ? <div className="page-back-row">{returnLink}{backLink}</div> : returnLink ?? backLink}
    {eyebrow ? <span className="eyebrow">{eyebrow}</span> : null}
    {/* Le azioni stanno sulla riga del titolo, centrate su di esso: allineate al
        fondo del blocco finivano sotto la riga dei dati. */}
    <div className="page-head-row">
      <h1 data-title={typeof title === "string" ? title : undefined}>{title}{badges}{help}</h1>
      {actions ? <div className="page-head-actions">{actions}</div> : null}
    </div>
    {meta ? <div className="page-head-meta">{meta}</div> : null}
  </div>;
  return <header className="page-head">
    {leading ? <div className="page-head-lead">{leading}{titleBlock}</div> : titleBlock}
  </header>;
}

/** Una card bianca con bordo: titolo, a destra le note o i comandi, poi il contenuto. */
export function Card({ title, aside, children, className = "", id, flush = false }: {
  title?: ReactNode;
  aside?: ReactNode;
  children: ReactNode;
  className?: string;
  id?: string;
  /** Senza margine interno: il contenuto (una fascia, una tabella) va da bordo a bordo. */
  flush?: boolean;
}) {
  return <section className={`card${flush ? " card-flush" : ""} ${className}`.trim()} id={id}>
    {title || aside ? <div className="card-head">
      {title ? <h2>{title}</h2> : null}
      {aside ? <div className="card-aside">{aside}</div> : null}
    </div> : null}
    {children}
  </section>;
}

export interface Measure {
  label: ReactNode;
  value: ReactNode;
  detail?: ReactNode;
}

/**
 * La fascia di misure: quattro o cinque numeri in una riga, divisi da righe
 * verticali, al posto di quattro scatole separate.
 */
export function MeasureStrip({ items, className = "", boxed = true }: {
  items: Measure[];
  className?: string;
  /** Con bordo proprio; senza, si appoggia a una card. */
  boxed?: boolean;
}) {
  return <dl className={`measure-strip${boxed ? " measure-strip-boxed" : ""} ${className}`.trim()}
    style={{ "--measures": items.length } as CSSProperties}>
    {items.map((item, index) => <div key={index}>
      <dt className="label">{item.label}</dt>
      <dd className="figure">{item.value}</dd>
      {item.detail != null ? <dd className="measure-detail">{item.detail}</dd> : null}
    </div>)}
  </dl>;
}
