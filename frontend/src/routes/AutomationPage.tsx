import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { getAutomation, saveAutomation } from "../api/automation";
import { PageHead } from "../components/ui/Layout";
import { Pill } from "../components/ui/Pill";
import Switch from "../components/ui/Switch";
import ViewTabs, { TabCount } from "../components/ui/ViewTabs";
import { GuideHelp } from "../guide/GuideHelp";
import { errorMessage } from "../lib/format";
import type { AutomationOverview, AutomationPolicy } from "../types/automation";
import { InstrumentsTab } from "./automation/InstrumentsTab";
import { AUTOMATION_TABS, parseAutomationTab, plural, type AutomationTab } from "./automation/model";
import { RunsTab } from "./automation/RunsTab";
import { SettingsTab } from "./automation/SettingsTab";
import { StatusTab } from "./automation/StatusTab";
import "../styles/automation.css";

/**
 * Le Automazioni a quattro linguette: Stato, Strumenti, Registro e
 * Impostazioni. L'interruttore generale sta nella testata e salva subito; le
 * altre modifiche (anche il mercato scelto negli Strumenti) vanno nella barra
 * delle modifiche non salvate.
 */
export default function AutomationPage() {
  const [params, setParams] = useSearchParams();
  const tab = parseAutomationTab(params.get("tab"));
  const generation = useRef(0);
  const savingRef = useRef(false);
  /** L'ultima policy letta: una bozza ancora uguale segue gli aggiornamenti. */
  const lastPolicy = useRef<string | null>(null);
  const [data, setData] = useState<AutomationOverview | null>(null);
  const [draft, setDraft] = useState<AutomationPolicy | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [saving, setSaving] = useState(false);
  const [query, setQuery] = useState("");

  useEffect(() => {
    let stopped = false;
    let loading = false;
    async function load() {
      if (loading || document.hidden || savingRef.current) return;
      const requestGeneration = generation.current;
      loading = true;
      try {
        const overview = await getAutomation();
        if (!stopped && generation.current === requestGeneration) {
          const previous = lastPolicy.current;
          lastPolicy.current = JSON.stringify(overview.policy);
          setData(overview);
          setDraft((current) => !current || JSON.stringify(current) === previous ? overview.policy : current);
          setError("");
        }
      } catch (cause) {
        if (!stopped && generation.current === requestGeneration) setError(errorMessage(cause));
      } finally { loading = false; }
    }
    void load();
    const timer = window.setInterval(() => void load(), 10000);
    const onVisible = () => { if (!document.hidden) void load(); };
    document.addEventListener("visibilitychange", onVisible);
    return () => { stopped = true; window.clearInterval(timer); document.removeEventListener("visibilitychange", onVisible); };
  }, []);

  const dirty = Boolean(data && draft && JSON.stringify(data.policy) !== JSON.stringify(draft));

  function chooseTab(next: AutomationTab) {
    setParams((current) => {
      const updated = new URLSearchParams(current);
      if (next === "stato") updated.delete("tab");
      else updated.set("tab", next);
      return updated;
    }, { replace: true });
  }

  function patch(changes: Partial<AutomationPolicy>) {
    setDraft((current) => current ? { ...current, ...changes } : current);
    setMessage("");
  }

  async function store(policy: AutomationPolicy, done: (saved: AutomationOverview) => string) {
    generation.current += 1;
    savingRef.current = true;
    setSaving(true); setError(""); setMessage("");
    try {
      const saved = await saveAutomation(policy);
      lastPolicy.current = JSON.stringify(saved.policy);
      setData(saved);
      setMessage(done(saved));
      return saved;
    } catch (cause) {
      setError(errorMessage(cause));
      return null;
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  }

  async function save() {
    if (!draft) return;
    const saved = await store(draft, (result) => result.policy.enabled ? "Impostazioni salvate. Gli aggiornamenti automatici sono attivi." : "Impostazioni salvate. Gli aggiornamenti automatici sono spenti.");
    if (saved) setDraft(saved.policy);
  }

  /** L'interruttore salva subito, senza portarsi dietro le altre modifiche in sospeso. */
  async function toggle(enabled: boolean) {
    if (!data) return;
    const saved = await store({ ...data.policy, enabled }, () => enabled ? "Aggiornamenti automatici attivi." : "Aggiornamenti automatici spenti: l'acquisizione già avviata può terminare.");
    if (saved) setDraft((current) => current ? { ...current, enabled: saved.policy.enabled } : saved.policy);
  }

  const enabled = data?.policy.enabled ?? false;
  const meta = data ? <>
    <span>{data.running_count ? `${plural(data.running_count, "acquisizione", "acquisizioni")} in corso` : "Nessuna acquisizione in corso"} · {data.pending_count} in coda</span>
    <span>Storico, cambi e holdings anche a browser chiuso</span>
    <span>Prezzi correnti solo con qualcuno collegato: <b>{data.users_present ? "ora sì" : "ora nessuno"}</b></span>
  </> : null;
  const counts: Partial<Record<AutomationTab, number>> = data ? { strumenti: data.cards.length } : {};

  return <main className="workspace-page automation-page">
    <section className="page-section">
      <div className="page-band full-bleed">
        <PageHead eyebrow="Amministrazione" title="Automazioni"
          badges={data ? <Pill tone={enabled ? "measured" : "neutral"}>{enabled ? "attive" : "disattivate"}</Pill> : null}
          help={<GuideHelp topic="aggiornamenti" />}
          meta={meta}
          actions={data ? <Switch checked={enabled} disabled={saving} onChange={(checked) => void toggle(checked)}>Aggiornamenti automatici</Switch> : null} />
        <ViewTabs label="Schede delle Automazioni" tabs={AUTOMATION_TABS} active={tab} onChoose={chooseTab}
          after={(value) => <TabCount value={counts[value]} />} />
      </div>

      {error ? <div className="error-banner" role="alert">{error}</div> : null}
      {message ? <div className="status-banner" role="status">{message}</div> : null}

      {!data || !draft ? <p className="muted">Caricamento delle automazioni…</p> : <>
        {tab === "stato" ? <StatusTab data={data} onPickMarket={(name) => { setQuery(name); chooseTab("strumenti"); }} /> : null}
        {tab === "strumenti" ? <InstrumentsTab data={data} draft={draft} onPatch={patch} query={query} onQuery={setQuery} /> : null}
        {tab === "registro" ? <RunsTab /> : null}
        {tab === "impostazioni" ? <SettingsTab data={data} draft={draft} onPatch={patch} /> : null}
      </>}

      {dirty ? <div className="draft-bar" role="region" aria-label="Modifiche non salvate">
        <span>Modifiche non salvate alle impostazioni delle automazioni.</span>
        <div className="draft-bar-actions">
          <button type="button" className="button" disabled={saving} onClick={() => { setDraft(data!.policy); setMessage(""); }}>Scarta</button>
          <button type="button" className="button button-primary" disabled={saving} onClick={() => void save()}>{saving ? "Salvataggio…" : "Salva impostazioni"}</button>
        </div>
      </div> : null}
    </section>
  </main>;
}
