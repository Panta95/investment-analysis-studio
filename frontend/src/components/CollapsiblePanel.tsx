import { createContext, useContext, useEffect, useId, useRef, useState, type CSSProperties, type ReactNode, type Ref } from "react";
import { useLocation } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { usePersistentPreference } from "../hooks/usePersistentPreference";
import { panelStorageKey, scrollStorageKey } from "../lib/panels";

const PanelScope = createContext("");

const serializeOpen = (open: boolean) => open ? "open" : "closed";
function parseHeight(raw: string | null) {
  const value = Number(raw);
  return raw != null && Number.isFinite(value) && value >= 160 && value <= 10000 ? value : null;
}
const serializeHeight = (value: number | null) => value == null ? null : String(value);

interface Props {
  panelId: string;
  title: ReactNode;
  summary?: ReactNode;
  children: ReactNode;
  defaultOpen?: boolean;
  className?: string;
}

/** Native details keeps forms and their drafts mounted while hidden. */
export default function CollapsiblePanel(props: Props) {
  const { user } = useAuth();
  const { pathname } = useLocation();
  const parentScope = useContext(PanelScope);
  const storageKey = panelStorageKey(user?.id, pathname, props.panelId);
  return <PanelScope value={`${parentScope}/${props.panelId}`}><StoredPanel key={storageKey} {...props} storageKey={storageKey} /></PanelScope>;
}

function StoredPanel({ storageKey, title, summary, children, defaultOpen = true, className = "" }: Props & { storageKey: string }) {
  const [open, remember] = usePersistentPreference(storageKey,
    saved => saved == null ? defaultOpen : saved === "open", serializeOpen);
  return <details className={`panel-surface collapsible-panel compact-panel ${className}`} open={open}
    onToggle={event => remember(event.currentTarget.open)}>
    <summary className="panel-header collapsible-summary" onClick={event => {
      // Persist at activation time: the native toggle event is queued and a
      // navigation immediately after clicking could otherwise lose the choice.
      event.preventDefault(); remember(!open);
    }}><strong>{title}</strong>{summary != null && <span className="panel-summary">{summary}</span>}</summary>
    <div className="compact-panel-body">{children}</div>
  </details>;
}

interface ScrollBoxProps {
  label: string;
  children: ReactNode;
  className?: string;
  scrollId?: string;
  scopeId?: string;
  natural?: boolean;
  resizable?: boolean;
  regionRef?: Ref<HTMLDivElement>;
}

export function ScrollBox(props: ScrollBoxProps) {
  const { user } = useAuth();
  const { pathname } = useLocation();
  const scope = useContext(PanelScope);
  const storageKey = scrollStorageKey(user?.id, pathname, scope, props.scopeId, props.scrollId ?? props.label);
  return <ResizableScrollBox key={storageKey} {...props} storageKey={storageKey} />;
}

function ResizableScrollBox({ label, children, className = "", natural = false, resizable = true, regionRef, storageKey }: ScrollBoxProps & { storageKey: string }) {
  const id = useId();
  const region = useRef<HTMLDivElement>(null);
  const drag = useRef<{ y: number; height: number } | null>(null);
  const [saved, save] = usePersistentPreference(storageKey, parseHeight, serializeHeight);
  // Durante il trascinamento l'altezza cambia a ogni movimento: si ricorda al rilascio.
  const [dragged, setDragged] = useState<number | null>(null);
  const height = dragged ?? saved;
  const [measured, setMeasured] = useState(0);
  const [viewportHeight, setViewportHeight] = useState(() => window.innerHeight);
  const maximum = Math.max(1, Math.floor(viewportHeight * .85));
  const minimum = Math.min(160, maximum);
  const clamp = (value: number) => Math.min(maximum, Math.max(minimum, Math.round(value)));
  const latestHeight = useRef(height);
  latestHeight.current = height;

  useEffect(() => {
    const observer = new ResizeObserver(() => setMeasured(region.current?.getBoundingClientRect().height ?? 0));
    if (region.current) observer.observe(region.current);
    const resize = () => setViewportHeight(window.innerHeight);
    window.addEventListener("resize", resize);
    return () => { observer.disconnect(); window.removeEventListener("resize", resize); };
  }, []);

  function remember(value: number | null) {
    latestHeight.current = value;
    setDragged(null);
    save(value);
  }

  return <div className="resizable-scrollbox">
    <div ref={element => {
      region.current = element;
      if (typeof regionRef === "function") regionRef(element);
      else if (regionRef) regionRef.current = element;
    }} id={id} className={`${natural ? "" : "panel-scroll"} ${className}${!natural && resizable && height != null ? " has-custom-height" : ""}`}
      style={!natural && resizable && height != null ? { "--panel-height": `${height}px` } as CSSProperties : undefined}
      role="region" aria-label={label} tabIndex={0}>{children}</div>
    {!natural && resizable && measured > 0 && <div className="panel-size-controls">
      <div className="panel-resize-handle" role="separator" aria-orientation="horizontal" tabIndex={0}
        aria-label={`Altezza · ${label}`} aria-controls={id} aria-valuemin={Math.min(minimum, Math.round(measured))} aria-valuemax={maximum}
        aria-valuenow={Math.round(measured)} aria-valuetext={`${Math.round(measured)} pixel`}
        title="Trascina per ridimensionare; usa le frecce su e giù da tastiera"
        onPointerDown={event => {
          if (event.button !== 0) return;
          event.preventDefault(); event.currentTarget.focus();
          drag.current = { y: event.clientY, height: region.current?.getBoundingClientRect().height ?? 0 };
          event.currentTarget.setPointerCapture(event.pointerId);
        }}
        onPointerMove={event => {
          if (!drag.current) return;
          const next = clamp(drag.current.height + event.clientY - drag.current.y);
          latestHeight.current = next; setDragged(next);
        }}
        onPointerUp={event => {
          if (!drag.current) return;
          drag.current = null; remember(latestHeight.current);
          event.currentTarget.releasePointerCapture(event.pointerId);
        }}
        onLostPointerCapture={() => { if (drag.current) { drag.current = null; remember(latestHeight.current); } }}
        onKeyDown={event => {
          if (!["ArrowUp", "ArrowDown", "Home", "End"].includes(event.key)) return;
          event.preventDefault();
          remember(clamp(event.key === "Home" ? minimum : event.key === "End" ? maximum : measured + (event.key === "ArrowDown" ? 32 : -32)));
        }}><span aria-hidden="true">↕ Trascina per ridimensionare</span></div>
      <button type="button" className="secondary-link-button compact-link-button" disabled={height == null}
        aria-label={`Ripristina altezza · ${label}`} onClick={() => remember(null)}>Ripristina altezza</button>
    </div>}
  </div>;
}
