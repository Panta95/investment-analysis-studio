// Cattura screenshot delle pagine chiave della web app (Investment Analysis Studio)
// a due larghezze, per una verifica visiva di grafica/impaginazione e responsive.
//
// Prerequisiti: la app deve essere in esecuzione (.\run-app.ps1) e Playwright
// installato (npm install && npx playwright install chromium).
//
// Uso (PowerShell):
//   $env:SCREENSHOT_USER="tuo_utente"; $env:SCREENSHOT_PASS="tua_password"; npm run shoot
//
// Variabili d'ambiente:
//   SCREENSHOT_USER / SCREENSHOT_PASS  credenziali di un utente esistente (obbligatorie)
//   BASE_URL                            default http://127.0.0.1:8000
//   HEADED=1                            mostra il browser (debug), altrimenti headless

import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { mkdirSync } from "node:fs";

import { chromium } from "playwright";

const HERE = dirname(fileURLToPath(import.meta.url));
// OUT_DIR permette di tenere separate piu' campagne (es. app reale vs sandbox).
const OUTPUT_DIR = join(HERE, process.env.OUT_DIR || "output");

const BASE_URL = (process.env.BASE_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
const USER = process.env.SCREENSHOT_USER;
const PASS = process.env.SCREENSHOT_PASS;
const HEADED = process.env.HEADED === "1";
// Il tema scuro non e' il chiaro ribaltato: e' scelto, quindi va guardato. Con
// THEME=dark si fotografa la app in scuro (Playwright dichiara la preferenza di sistema,
// e la app la segue perche' il tema predefinito e' "Auto").
const THEME = process.env.THEME === "dark" ? "dark" : "light";

if (!USER || !PASS) {
  console.error(
    "Mancano le credenziali: imposta SCREENSHOT_USER e SCREENSHOT_PASS " +
      "(un utente gia' esistente nella app)."
  );
  process.exit(1);
}

const viewports = [
  { name: "desktop", width: 1440, height: 900 },
  { name: "mobile", width: 480, height: 900 },
];

// Rotte stabili (non richiedono un id dinamico). Le sotto-tab del Patrimonio
// (wealth/portfolios/groups/accounts) sono rotte a se', quindi gia' coperte.
const routes = [
  { name: "analysis", path: "/analysis" },
  { name: "instruments", path: "/instruments" },
  { name: "instruments-new", path: "/instruments/new" },
  { name: "models", path: "/models" },
  { name: "wealth", path: "/wealth" },
  { name: "portfolios", path: "/portfolios" },
  { name: "groups", path: "/groups" },
  { name: "accounts", path: "/accounts" },
  { name: "guide", path: "/guide" },
];

async function gotoStable(page, url) {
  // networkidle e' l'ideale, ma alcune pagine fanno fetch in background:
  // se non si stabilizza in tempo, si procede comunque allo screenshot.
  try {
    await page.goto(url, { waitUntil: "networkidle", timeout: 15000 });
  } catch {
    await page.goto(url, { waitUntil: "domcontentloaded", timeout: 15000 }).catch(() => {});
  }
  // Piccola pausa per il render dei grafici SVG e delle transizioni.
  await page.waitForTimeout(700);
}

async function login(page) {
  await page.goto(BASE_URL + "/", { waitUntil: "domcontentloaded" });
  const submit = page.locator('button[type="submit"]');
  try {
    await submit.waitFor({ state: "visible", timeout: 10000 });
  } catch {
    throw new Error(
      "Form di login non trovato: la app e' avviata? (se e' il primo avvio potrebbe " +
        "chiedere il setup del primo utente)."
    );
  }

  await page.fill('input[autocomplete="username"]', USER);
  await page.fill('input[type="password"]', PASS);

  // La risposta va intercettata PRIMA del click, per poterla diagnosticare.
  const responsePromise = page
    .waitForResponse((r) => r.url().includes("/api/auth/login"), { timeout: 15000 })
    .catch(() => null);
  await submit.click();
  const response = await responsePromise;

  try {
    await page.waitForSelector(".app-nav", { timeout: 10000 });
    return;
  } catch {
    // Login non andato a buon fine: raccogli tutti gli indizi utili.
  }

  const status = response ? response.status() : "nessuna risposta dal server";
  let body = "";
  if (response) {
    body = await response.text().catch(() => "");
  }
  const banner = await page
    .locator(".error-banner")
    .first()
    .textContent()
    .catch(() => null);

  throw new Error(
    [
      "Login non riuscito.",
      `  utente inviato : "${USER}"  (password: ${PASS.length} caratteri)`,
      `  POST /api/auth/login -> ${status}`,
      banner ? `  messaggio a schermo: ${banner.trim()}` : null,
      body ? `  corpo risposta: ${body.slice(0, 200)}` : null,
      "",
      "  Se la password ha caratteri come $ ; ` usa gli APICI SINGOLI in PowerShell:",
      "    $env:SCREENSHOT_USER='utente'; $env:SCREENSHOT_PASS='pa$$word'; npm run shoot",
      "  (con le virgolette doppie PowerShell interpreta $ e la password arriva storpiata)",
    ]
      .filter(Boolean)
      .join("\n")
  );
}

async function capture(page, viewport, name, saved) {
  const file = join(OUTPUT_DIR, `${name}.${viewport.name}.png`);
  await page.screenshot({ path: file, fullPage: true });
  saved.push(file);
}

// Best-effort: apre la prima entita' di dettaglio raggiungibile da una lista,
// se presente. Saltata senza errori se non ci sono dati.
async function captureFirstDetail(page, viewport, listPath, hrefPrefix, name, saved) {
  try {
    await gotoStable(page, BASE_URL + listPath);
    const href = await page.evaluate((prefix) => {
      const links = Array.from(document.querySelectorAll(`a[href^="${prefix}"]`));
      const target = links.find((a) => a.getAttribute("href") !== `${prefix}new`);
      return target ? target.getAttribute("href") : null;
    }, hrefPrefix);
    if (!href) return;
    await gotoStable(page, BASE_URL + href);
    await capture(page, viewport, name, saved);
  } catch (error) {
    console.warn(`  (dettaglio ${name} saltato: ${error.message})`);
  }
}

// Benchmark e modello obiettivo non compaiono finche' non li si sceglie dalla
// tendina: senza questo passaggio le parti piu' interessanti della pagina (curva
// sovrapposta, extra-rendimento, beta; scostamento e operazioni da fare)
// resterebbero invisibili, e lo screenshot fotograferebbe un menu chiuso.
async function captureFromDropdown(page, viewport, { emptyOption, apiMarker, name }, saved) {
  try {
    const select = page.locator("select").filter({ hasText: emptyOption }).first();
    if (!(await select.count())) return;
    const options = select.locator("option");
    // La prima opzione e' il "nessuno": si prende quella dopo.
    const value = await options.nth(1).getAttribute("value");
    if (!value) return;
    // La risposta va intercettata PRIMA di scegliere, come nel login: la fetch
    // parte nel gestore dell'evento e puo' concludersi prima che si arrivi ad
    // aspettarla. Mettendosi in ascolto dopo, ogni tanto si aspetta una risposta
    // gia' arrivata, e si aspetta per sempre.
    const response = page
      .waitForResponse((r) => r.url().includes(apiMarker), { timeout: 15000 })
      .catch(() => null);
    await select.selectOption(value);
    await response;
    await page.waitForTimeout(900);
    await capture(page, viewport, name, saved);
  } catch (error) {
    console.warn(`  (${name} saltato: ${error.message})`);
  }
}

async function openTab(page, label) {
  const tab = page.locator(".tab", { hasText: label }).first();
  if (!(await tab.count())) return false;
  await tab.click();
  await page.waitForTimeout(800);
  return true;
}

// Le sotto-viste del portafoglio reale sono bottoni, non rotte: senza un clic non
// si vedono mai, e sono tre delle tabelle piu' dense della app.
async function captureTabs(page, viewport, tabs, prefix, saved) {
  for (const tab of tabs) {
    try {
      if (!(await openTab(page, tab.label))) continue;
      await capture(page, viewport, `${prefix}-${tab.name}`, saved);
    } catch (error) {
      console.warn(`  (tab ${tab.name} saltato: ${error.message})`);
    }
  }
}

// La pagina di analisi si apre vuota: senza scegliere gli strumenti e premere
// "Calcola" i grafici restano bianchi, e lo screenshot fotografa un
// modulo da compilare invece della funzionalita'. Si scelgono le schede salvate
// (non i simboli a mano) perche' sono le uniche che portano un cardId, e senza
// cardId il confronto del sottostante non si abilita.
async function captureAnalysis(page, viewport, saved) {
  try {
    await gotoStable(page, BASE_URL + "/analysis");

    // La pagina ricorda l'ultima sessione: si parte da un'analisi nuova.
    let remove = page.locator(".sel-chip");
    while (await remove.count()) {
      await remove.first().getByRole("button", { name: /^Azioni su / }).click();
      await page.getByRole("menuitem", { name: "Togli dal confronto", exact: true }).click();
      await page.waitForTimeout(150);
      remove = page.locator(".sel-chip");
    }

    const available = await (await page.request.get(BASE_URL + "/api/cards?limit=200&status=active")).json();
    const funds = available.results.filter(card => ["etf", "fund"].includes(card.instrument_type) && card.snapshot_count > 0);
    // Due schede con la composizione bastano alla sovrapposizione.
    const names = funds.slice(0, 2).map(card => card.name);
    if (!names.length) return;
    await page.getByRole("region", { name: "Selezione del confronto" }).getByRole("button", { name: "Aggiungi", exact: true }).click();
    for (const name of names) {
      await page.getByRole("region", { name: "Archivio, modelli e portafogli" }).getByRole("button", { name: `Aggiungi ${name}`, exact: true }).click();
      await page.waitForTimeout(200);
    }
    await page.locator("dialog.side-panel").getByRole("button", { name: "Fine", exact: true }).click();

    const analysis = page
      .waitForResponse((r) => r.url().includes("/analysis/compare"), { timeout: 90000 })
      .catch(() => null);
    await page.getByRole("button", { name: "Calcola", exact: true }).click();
    await analysis;
    await page.waitForTimeout(1500);
    await capture(page, viewport, "analysis-computed", saved);

    if (!(await compareHoldings(page))) return;
    await capture(page, viewport, "analysis-holdings-overlap", saved);
  } catch (error) {
    console.warn(`  (analisi calcolata saltata: ${error.message})`);
  }
}

async function compareHoldings(page) {
  const comparison = page
    .waitForResponse((r) => r.url().includes("/holdings/compare"), { timeout: 30000 })
    .catch(() => null);
  await page.getByRole("navigation", { name: "Risultati del confronto" }).getByRole("button", { name: "Composizione", exact: true }).click();
  if (!(await comparison)) return false;
  await page.waitForTimeout(900);
  return true;
}

async function main() {
  mkdirSync(OUTPUT_DIR, { recursive: true });
  const browser = await chromium.launch({ headless: !HEADED });
  const saved = [];

  try {
    for (const viewport of viewports) {
      console.log(
        `\n== Viewport ${viewport.name} (${viewport.width}x${viewport.height}) · tema ${THEME} ==`
      );
      const context = await browser.newContext({
        viewport: { width: viewport.width, height: viewport.height },
        colorScheme: THEME,
      });
      const page = await context.newPage();

      await login(page);
      console.log("  login ok");

      for (const route of routes) {
        await gotoStable(page, BASE_URL + route.path);
        await capture(page, viewport, route.name, saved);
        console.log(`  ${route.path}`);
      }

      await captureFirstDetail(
        page,
        viewport,
        "/instruments",
        "/instruments/",
        "instrument-detail",
        saved
      );
      await captureFirstDetail(page, viewport, "/models", "/models/", "model-detail", saved);
      // Il conto e' anche l'intermediario: la sua pagina porta i costi di un eseguito
      // (che rendono eseguibili i consigli) e la vista aggregata "quanto ho qui".
      await captureFirstDetail(
        page,
        viewport,
        "/accounts",
        "/accounts/",
        "account-detail",
        saved
      );
      // Il portafoglio reale e' la pagina piu' densa che abbiamo (curva del valore,
      // drawdown, volatilita' rolling, contributo al risultato): senza, le parti
      // piu' delicate dell'impaginazione non si vedono mai.
      await captureFirstDetail(
        page,
        viewport,
        "/portfolios",
        "/portfolios/real/",
        "real-portfolio-detail",
        saved
      );
      // Il portafoglio reale e' diviso in viste: ognuna e' una schermata a se', e senza
      // cliccarla non esiste. Benchmark e modello vivono dentro due di queste.
      await captureTabs(
        page,
        viewport,
        [
          { name: "positions", label: "Posizioni" },
          { name: "transactions", label: "Operazioni" },
          { name: "allocation", label: "Composizione" }
        ],
        "real-portfolio",
        saved
      );

      await openTab(page, "Andamento");
      await captureFromDropdown(
        page,
        viewport,
        {
          emptyOption: "Nessun benchmark",
          apiMarker: "benchmark_",
          name: "real-portfolio-benchmark"
        },
        saved
      );

      // Scegliere il modello accende anche il piano di ingresso, che sta subito sotto.
      await openTab(page, "Pianificazione");
      await captureFromDropdown(
        page,
        viewport,
        {
          emptyOption: "Nessun modello",
          apiMarker: "/rebalance",
          name: "real-portfolio-rebalance"
        },
        saved
      );

      // Per ultima l'analisi: e' la piu' lenta (scarica prezzi) e la piu' fragile.
      await captureAnalysis(page, viewport, saved);

      await context.close();
    }
  } finally {
    await browser.close();
  }

  console.log(`\nScreenshot generati in ${OUTPUT_DIR}:`);
  for (const file of saved) console.log(`  - ${file}`);
}

main().catch((error) => {
  console.error(`\nErrore: ${error.message}`);
  process.exit(1);
});
