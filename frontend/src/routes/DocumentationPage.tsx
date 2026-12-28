import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";

import { useAuth } from "../auth/AuthContext";
import Icon from "../components/ui/Icon";
import { PageHead } from "../components/ui/Layout";
import { chapters, getTopic, orderedTopics, searchTopics, type GuideTopic } from "../guide/catalog";
import "../styles/guide.css";

/** Una voce di "In questa pagina": un riquadro o un approfondimento dell'articolo. */
interface Anchor { id: string; label: string }
interface AppLink { href: string; label: string }

const JOURNEY = [["creare-conto", "Conto di liquidità"], ["creare-portafoglio", "Portafoglio reale"], ["storico", "Operazioni"], ["verifica-patrimonio", "Verifica patrimonio"]];

/**
 * La Guida a tre colonne: indice dei capitoli con gli argomenti del capitolo
 * aperto, un articolo per volta, "In questa pagina" con i collegamenti
 * all'app. La ricerca sta nella testata, con la scorciatoia "/". Gli
 * indirizzi restano /guide#argomento, come quelli del (?) nelle pagine.
 */
export default function DocumentationPage() {
  const { isAdmin } = useAuth();
  const { hash, key } = useLocation();
  const requested = hash.slice(1);
  const found = requested ? getTopic(requested) : orderedTopics[0];
  const topic: GuideTopic = found ?? orderedTopics[0];
  const chapterIndex = chapters.findIndex((chapter) => chapter.id === topic.chapter);
  const chapter = chapters[chapterIndex];
  const position = orderedTopics.indexOf(topic);
  const previous = orderedTopics[position - 1];
  const next = orderedTopics[position + 1];
  const article = useRef<HTMLElement>(null);
  const [anchors, setAnchors] = useState<Anchor[]>([]);
  const [appLinks, setAppLinks] = useState<AppLink[]>([]);
  const [related, setRelated] = useState<GuideTopic[]>([]);

  useLayoutEffect(() => {
    window.scrollTo(0, 0);
    if (hash) document.getElementById(topic.id)?.focus({ preventScroll: true });
  }, [hash, key, topic.id]);

  // "In questa pagina", "Nell'app" e "Vedi anche" si ricavano dall'articolo:
  // il catalogo è prosa, senza sottosezioni dichiarate.
  useLayoutEffect(() => {
    const node = article.current;
    if (!node) return;
    const found: Anchor[] = [];
    node.querySelectorAll<HTMLElement>(".guide-prose .guide-example, .guide-prose details > summary, .guide-prose .guide-check").forEach((element, index) => {
      const target = element.tagName === "SUMMARY" ? element.parentElement! : element;
      target.id = `${topic.id}--${index + 1}`;
      const label = element.tagName === "SUMMARY" ? element.textContent?.trim() ?? "" : element.classList.contains("guide-example") ? "Esempio" : "Verifica";
      found.push({ id: target.id, label });
    });
    setAnchors(found);
    const links = new Map<string, string>();
    const topicsLinked = new Set<string>();
    node.querySelectorAll<HTMLAnchorElement>(".guide-prose a[href]").forEach((link) => {
      const href = link.getAttribute("href")!;
      if (href.startsWith("/guide#")) {
        const target = getTopic(href.slice("/guide#".length));
        if (target && target.id !== topic.id) topicsLinked.add(target.id);
      } else if (href.startsWith("/") && !links.has(href)) {
        links.set(href, link.textContent?.trim() ?? href);
      }
    });
    setAppLinks([...links].slice(0, 5).map(([href, label]) => ({ href, label })));
    const seeAlso = orderedTopics.filter((item) => topicsLinked.has(item.id));
    setRelated(seeAlso.length ? seeAlso.slice(0, 4) : orderedTopics.filter((item) => item.chapter === topic.chapter && item.id !== topic.id).slice(0, 3));
  }, [topic.id, isAdmin]);

  return <main className="workspace-page guide-page">
    <section className="page-section">
      <div className="page-band full-bleed">
        <PageHead eyebrow="Guida pratica" title="Usa l’app, dal primo conto alle analisi"
          meta={<><span>{chapters.length} capitoli, {orderedTopics.length} argomenti</span><span>tutti gli esempi sono fittizi</span></>}
          actions={<GuideSearch />} />
      </div>

      <div className="guide-layout">
        <nav className="card guide-index" aria-label="Indice della guida">
          <span className="label">Capitoli</span>
          <ol>
            {chapters.map((item, index) => {
              const first = orderedTopics.find((entry) => entry.chapter === item.id)!;
              const open = item.id === chapter.id;
              return <li key={item.id} className={open ? "is-current" : undefined}>
                <Link to={`/guide#${first.id}`} aria-current={open ? "true" : undefined}><span>{index + 1}</span>{item.title}</Link>
                {open ? <ul>{orderedTopics.filter((entry) => entry.chapter === item.id).map((entry) =>
                  <li key={entry.id}><Link to={`/guide#${entry.id}`} aria-current={entry.id === topic.id ? "location" : undefined}>{entry.title}</Link></li>)}
                </ul> : null}
              </li>;
            })}
          </ol>
        </nav>

        <div className="guide-body">
          {requested && !found ? <p className="guide-missing" role="status">Questo argomento non è disponibile. Scegli una voce nell’indice della guida.</p> : null}
          <article ref={article} className="card guide-article" aria-labelledby={topic.id}>
            <span className="label">{chapterIndex + 1} · {chapter.title}</span>
            <h2 id={topic.id} tabIndex={-1}>{topic.title}</h2>
            <p className="guide-lead">{topic.description}</p>
            {topic.chapter === "iniziare" ? <ol className="guide-journey" aria-label="Percorso iniziale">
              {JOURNEY.map(([id, label], index) => <li key={id}><span aria-hidden="true">{index + 1}</span>
                <Link to={`/guide#${id}`} aria-current={id === topic.id ? "step" : undefined}>{label}</Link></li>)}
            </ol> : null}
            {topic.id === "preparazione" ? <div className="guide-paths">
              <Link to="/guide#storico"><strong>Ho le operazioni passate</strong><span>Percorso A · Ricostruisci lo storico</span></Link>
              <Link to="/guide#situazione-attuale"><strong>Parto dai titoli che possiedo</strong><span>Percorso B · Situazione attuale</span></Link>
            </div> : null}
            <div className="guide-prose">{topic.content(isAdmin)}</div>
          </article>
          <nav className="guide-pager" aria-label="Argomento precedente e successivo">
            {previous ? <Link to={`/guide#${previous.id}`}><small>← Precedente</small><b>{previous.title}</b></Link> : <span />}
            {next ? <Link to={`/guide#${next.id}`}><small>Successivo →</small><b>{next.title}</b></Link> : <span />}
          </nav>
        </div>

        <aside className="guide-rail" aria-label="In questa pagina">
          {anchors.length ? <>
            <span className="label">In questa pagina</span>
            <div className="guide-rail-list">{anchors.map((anchor) => <button key={anchor.id} type="button"
              onClick={() => { const target = document.getElementById(anchor.id); if (target instanceof HTMLDetailsElement) target.open = true; target?.scrollIntoView({ block: "start", behavior: "smooth" }); }}>{anchor.label}</button>)}</div>
          </> : null}
          {appLinks.length ? <>
            <span className="label">Nell’app</span>
            <div className="guide-rail-app">{appLinks.map((link) => <Link key={link.href} to={link.href}>{link.label}<Icon name="right" size={12} /></Link>)}</div>
          </> : null}
          {related.length ? <>
            <span className="label">Vedi anche</span>
            <div className="guide-rail-list">{related.map((item) => <Link key={item.id} to={`/guide#${item.id}`}>{item.title}</Link>)}</div>
          </> : null}
        </aside>
      </div>
    </section>
  </main>;
}

/** La ricerca nella testata: risultati sotto il campo, "/" la apre da ogni punto della pagina. */
function GuideSearch() {
  const navigate = useNavigate();
  const { key } = useLocation();
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const matches = query.trim() ? searchTopics(query) : [];

  useEffect(() => { setQuery(""); setOpen(false); }, [key]);
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key !== "/" || event.ctrlKey || event.metaKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      if (target?.closest("input, textarea, select, [contenteditable='true'], dialog")) return;
      event.preventDefault();
      input.current?.focus();
    }
    function onDown(event: MouseEvent) {
      if (root.current && !root.current.contains(event.target as Node)) setOpen(false);
    }
    window.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onDown);
    return () => { window.removeEventListener("keydown", onKey); document.removeEventListener("mousedown", onDown); };
  }, []);

  return <div className="guide-search" ref={root}>
    <label className="guide-search-box">
      <Icon name="search" size={15} />
      <input ref={input} type="search" aria-label="Cerca nella guida" placeholder="Cerca: saldo, Fineco, cedole…" value={query}
        onFocus={() => setOpen(true)}
        onChange={(event) => { setQuery(event.target.value); setOpen(true); }}
        onKeyDown={(event) => {
          if (event.key === "Escape") { setQuery(""); setOpen(false); }
          if (event.key === "Enter" && matches[0]) navigate(`/guide#${matches[0].id}`);
        }} />
      <kbd aria-hidden="true">/</kbd>
    </label>
    {open && query.trim() ? <div className="guide-results" role="region" aria-label="Risultati della ricerca">
      <p role="status">{matches.length ? `${matches.length} ${matches.length === 1 ? "argomento trovato" : "argomenti trovati"}` : "Nessun argomento trovato. Prova con saldo, operazioni o prezzi."}</p>
      {matches.length ? <ul>{matches.map((item) => <li key={item.id}>
        <Link to={`/guide#${item.id}`}><b>{item.title}</b><small>{chapters.find((chapter) => chapter.id === item.chapter)?.title}</small></Link>
      </li>)}</ul> : null}
    </div> : null}
  </div>;
}
