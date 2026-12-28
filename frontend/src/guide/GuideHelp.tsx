import Icon from "../components/ui/Icon";
import { createContext, lazy, Suspense, useContext, useEffect, useState, type ReactNode } from "react";
import { useLocation } from "react-router-dom";
import type { GuideTopicId } from "./catalog";
import "../styles/guide.css";

const GuidePanel = lazy(() => import("./GuidePanel"));
const HelpContext = createContext<((topic: GuideTopicId, opener: HTMLElement) => void) | null>(null);

export function GuideHelpProvider({ children }: { children: ReactNode }) {
  const location = useLocation();
  const locationKey = `${location.key}:${location.pathname}${location.search}${location.hash}`;
  const [help, setHelp] = useState<{ topic: GuideTopicId; opener: HTMLElement; locationKey: string } | null>(null);
  useEffect(() => { setHelp(null); }, [locationKey]);
  return <HelpContext.Provider value={(topic, opener) => setHelp({ topic, opener, locationKey })}>
    {children}
    {help && help.locationKey === locationKey && <Suspense fallback={<p className="guide-loading" role="status">Caricamento guida…</p>}>
      <GuidePanel topicId={help.topic} opener={help.opener} onClose={() => setHelp(null)} />
    </Suspense>}
  </HelpContext.Provider>;
}

export function GuideHelp({ topic, label = "Come funziona" }: { topic: GuideTopicId; label?: string }) {
  const open = useContext(HelpContext);
  return <button type="button" className="help-chip guide-help" aria-haspopup="dialog"
    data-guide-topic={topic} onClick={event => open?.(topic, event.currentTarget)}><Icon name="help" size={13} />{label}</button>;
}
