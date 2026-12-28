import type { ReactElement } from "react";

/* Le icone dei mockup (docs/design/mockups), 16×16 a tratto: un solo disegno per
 * tutta l'app. Ereditano il colore dal testo; quelle di sola decorazione sono
 * aria-hidden, il nome lo porta il pulsante che le contiene. */

export type IconName =
  | "upload"
  | "file"
  | "user"
  | "users"
  | "lock"
  | "clock"
  | "play"
  | "book"
  | "db"
  | "pulse"
  | "ok"
  | "spark"
  | "x"
  | "folder"
  | "logout"
  | "history"
  | "cal"
  | "bank"
  | "merge"
  | "search"
  | "chev"
  | "right"
  | "left"
  | "undo"
  | "redo"
  | "refresh"
  | "warn"
  | "check"
  | "close"
  | "plus"
  | "swap"
  | "download"
  | "dots"
  | "help"
  | "edit"
  | "link"
  | "external"
  | "chart"
  | "grip"
  | "up"
  | "down";

const PATHS: Record<IconName, ReactElement> = {
  upload: <><path d="M8 11V3M5 6l3-3 3 3M3 13h10" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" /></>,
  file: <><path d="M4 2h5l3 3v9H4Z M9 2v3h3" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" /></>,
  user: <><circle cx="8" cy="5.5" r="2.8" fill="none" stroke="currentColor" strokeWidth="1.4" /><path d="M2.8 14c.6-2.6 2.7-4 5.2-4s4.6 1.4 5.2 4" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" /></>,
  users: <><circle cx="6" cy="5.5" r="2.4" fill="none" stroke="currentColor" strokeWidth="1.3" /><path d="M1.6 13.5c.5-2.2 2.2-3.4 4.4-3.4s3.9 1.2 4.4 3.4" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" /><path d="M10.6 3.4a2.3 2.3 0 0 1 0 4.4M12.2 10.3c1.1.5 1.9 1.6 2.2 3.2" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" /></>,
  lock: <><rect x="3.5" y="7" width="9" height="7" rx="1.5" fill="none" stroke="currentColor" strokeWidth="1.4" /><path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2" fill="none" stroke="currentColor" strokeWidth="1.4" /></>,
  clock: <><circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" strokeWidth="1.4" /><path d="M8 4.8V8l2.2 1.6" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" /></>,
  play: <><path d="M5 3.5v9l7-4.5Z" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" /></>,
  book: <><path d="M2.5 3.5c2-.8 3.8-.6 5.5.6v9c-1.7-1.2-3.5-1.4-5.5-.6Zm11 0c-2-.8-3.8-.6-5.5.6v9c1.7-1.2 3.5-1.4 5.5-.6Z" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinejoin="round" /></>,
  db: <><ellipse cx="8" cy="4" rx="5" ry="1.8" fill="none" stroke="currentColor" strokeWidth="1.3" /><path d="M3 4v8c0 1 2.2 1.8 5 1.8s5-.8 5-1.8V4M3 8c0 1 2.2 1.8 5 1.8s5-.8 5-1.8" fill="none" stroke="currentColor" strokeWidth="1.3" /></>,
  pulse: <><path d="M1.5 8.5h3l1.8-4 3 8 1.9-4h3.3" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" /></>,
  spark: <><path d="M7 1.8 8.3 5.7 12.2 7 8.3 8.3 7 12.2 5.7 8.3 1.8 7 5.7 5.7Z" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinejoin="round" /><path d="M12.5 10.5v3.5M10.75 12.25h3.5" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" /></>,
  ok: <><circle cx="8" cy="8" r="6.2" fill="none" stroke="currentColor" strokeWidth="1.3" /><path d="M5.2 8.2 7.1 10l3.7-4" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" /></>,
  x: <><circle cx="8" cy="8" r="6.2" fill="none" stroke="currentColor" strokeWidth="1.3" /><path d="M5.8 5.8l4.4 4.4M10.2 5.8l-4.4 4.4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" /></>,
  folder: <><path d="M2 4.5h4l1.5 1.5H14v6.5H2Z" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" /></>,
  logout: <><path d="M9.5 3H3.5v10h6M7 8h7M11.5 5.5 14 8l-2.5 2.5" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" /></>,
  history: <><path d="M2.5 8a5.5 5.5 0 1 0 1.6-3.9M2.5 2.5v2.6h2.6" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" /><path d="M8 5.3V8l1.9 1.3" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" /></>,
  cal: <><rect x="2.5" y="3.5" width="11" height="10" rx="1.5" fill="none" stroke="currentColor" strokeWidth="1.4" /><path d="M2.5 6.5h11M5.5 2v3M10.5 2v3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" /></>,
  bank: <><path d="M2 6 8 2.5 14 6M3 6.5v5.5M6.3 6.5v5.5M9.7 6.5v5.5M13 6.5v5.5M2 13.5h12" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" /></>,
  merge: <><path d="M4 2.5v3c0 2 4 2.5 4 5v3M12 2.5v3c0 2-4 2.5-4 5" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" /></>,
  search: <><circle cx="7" cy="7" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.6" /><path d="M10.5 10.5 14 14" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" /></>,
  chev: <><path d="M4 6l4 4 4-4" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" /></>,
  right: <><path d="M6 4l4 4-4 4" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" /></>,
  left: <><path d="M10 4 6 8l4 4" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" /></>,
  undo: <><path d="M5 4 2 7l3 3M2.5 7H10a3.5 3.5 0 0 1 0 7H8" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" /></>,
  redo: <><path d="M11 4l3 3-3 3M13.5 7H6a3.5 3.5 0 0 0 0 7h2" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" /></>,
  refresh: <><path d="M13 8a5 5 0 1 1-1.5-3.6M13 2.5V5h-2.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" /></>,
  warn: <><path d="M8 2 15 14H1Z" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" /><path d="M8 6.5v3.2" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" /><circle cx="8" cy="11.8" r="0.9" fill="currentColor" /></>,
  check: <><path d="M3 4.5h1.5M3 8h1.5M3 11.5h1.5M7 4.5h6M7 8h6M7 11.5h6" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" /></>,
  close: <><path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" /></>,
  plus: <><path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" /></>,
  swap: <><path d="M3 5h9l-2.5-2.5M13 11H4l2.5 2.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" /></>,
  download: <><path d="M8 3v8M5 8l3 3 3-3M3 13h10" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" /></>,
  dots: <><circle cx="3.5" cy="8" r="1.3" fill="currentColor" /><circle cx="8" cy="8" r="1.3" fill="currentColor" /><circle cx="12.5" cy="8" r="1.3" fill="currentColor" /></>,
  help: <><circle cx="8" cy="8" r="6.2" fill="none" stroke="currentColor" strokeWidth="1.3" /><path d="M6.3 6.3a1.8 1.8 0 1 1 2.4 1.7c-.5.2-.7.6-.7 1.1v.3" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" /><circle cx="8" cy="11.4" r="0.8" fill="currentColor" /></>,
  edit: <><path d="M3 13l.6-2.6L10.5 3.5l2 2-6.9 6.9Z" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" /></>,
  link: <><path d="M7 9a3 3 0 0 0 4.2 0l2-2A3 3 0 0 0 9 2.8l-.8.8M9 7a3 3 0 0 0-4.2 0l-2 2A3 3 0 0 0 7 13.2l.8-.8" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" /></>,
  external: <><path d="M9 3h4v4M13 3 7.5 8.5M11 9.5V13H3V5h3.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" /></>,
  chart: <><path d="M2.5 13.5h11M4 11l3-3.5 2.5 2L13 5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" /></>,
  grip: <><circle cx="6" cy="4" r="1.1" fill="currentColor" /><circle cx="10" cy="4" r="1.1" fill="currentColor" /><circle cx="6" cy="8" r="1.1" fill="currentColor" /><circle cx="10" cy="8" r="1.1" fill="currentColor" /><circle cx="6" cy="12" r="1.1" fill="currentColor" /><circle cx="10" cy="12" r="1.1" fill="currentColor" /></>,
  up: <><path d="M4 10l4-4 4 4" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" /></>,
  down: <><path d="M4 6l4 4 4-4" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" /></>,
};

export default function Icon({ name, size = 16 }: { name: IconName; size?: number }) {
  return <svg className="icon" width={size} height={size} viewBox="0 0 16 16" aria-hidden="true" focusable="false">{PATHS[name]}</svg>;
}

/** Il marchio dell'app: la linea che sale, su fondo teal. */
export function BrandMark() {
  return <span className="brand-mark" aria-hidden="true">
    <svg width="20" height="20" viewBox="0 0 20 20" focusable="false">
      <path d="M3 14.5 7.5 9.5l3 2.5L17 5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
      <circle cx="17" cy="5" r="1.6" fill="currentColor" />
    </svg>
  </span>;
}
