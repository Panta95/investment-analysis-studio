import { checkModelAllocation } from "./model-allocation-checks.mjs";
import { checkHoldingsPolicy } from './holdings-policy-checks.mjs';
import { checkFiscalDisplay } from "./fiscal-display-checks.mjs";
import { checkLedgers } from "./ledger-checks.mjs";
import { checkTax } from "./tax-checks.mjs";
import { checkAutomaticTax } from "./automatic-tax-checks.mjs";
import { checkCardLifecycle } from "./card-lifecycle-checks.mjs";
import { checkConstruction } from "./construction-checks.mjs";
import { checkAutomation } from "./automation-checks.mjs";
import { checkTargetModels } from "./target-model-checks.mjs";
import { checkPortfolioCategories } from "./portfolio-categories-checks.mjs";
import { checkEquivalents } from "./equivalents-checks.mjs";
import { checkWealthModes } from "./wealth-mode-checks.mjs";
import { checkGuide } from './guide-checks.mjs';
import { checkPlan } from './plan-checks.mjs';
import { checkAssistantAccess, checkAssistantForUsers, checkProfile, checkUsersAndProfiles } from './service-checks.mjs';
import { checkCrypto } from './crypto-checks.mjs';
// Asserzioni sulla build servita da FastAPI, su una copia temporanea della fixture.
import assert from 'node:assert/strict';
import { checkImports } from './import-checks.mjs';
import { checkImportSelection } from './import-selection-checks.mjs';
import { checkHistory } from './history-checks.mjs';
import { mkdirSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { checkRuntimeProviders } from './runtime-checks.mjs';
import { checkDiagnostics } from './diagnostics-checks.mjs';
import { checkUiBasics } from './ui-basics.mjs';
import { checkOrganization } from './organization-checks.mjs';
import { checkLayouts } from './layout-checks.mjs';
import { checkEtfOverlap } from './overlap-checks.mjs';
import { checkTransactionEntry } from './transaction-entry-checks.mjs';
import { checkRegressions } from './regression-checks.mjs';
import { checkFactorData } from './factor-checks.mjs';
import { checkFactorAnalysis } from './factor-analysis-checks.mjs';
import { checkInstrumentCreation } from './instrument-creation-checks.mjs';
import { checkPriceProtection } from './price-protection-checks.mjs';
import { addToComparison, comparisonItemAction, openNewOperation, rowAction } from './coverage.mjs';

const base = process.env.SANDBOX_URL;
assert(base && process.env.APP_TEST_INSTANCE === '1', 'Avviare tramite run-invariants.sh --e2e');
const out = join(dirname(fileURLToPath(import.meta.url)), 'output-check');
// Il collaudo completo è diviso in tre parti indipendenti, ognuna con il suo
// server e la sua copia della fixture: run-invariants.sh --e2e le esegue insieme.
// Senza E2E_PART le parti girano tutte qui, in sequenza.
const PARTS = ['base', 'analisi', 'registri'];
const PART = process.env.E2E_PART;
assert(!PART || PARTS.includes(PART), `E2E_PART sconosciuta: ${PART}`);
const runs = part => !PART || PART === part;
mkdirSync(out, { recursive: true });
const browser = await chromium.launch();
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
const page = await context.newPage();
const errors = [];
page.on('pageerror', error => errors.push(error.message));
await context.route('**/*', route => {
  const url = new URL(route.request().url());
  if (url.origin !== new URL(base).origin) {
    errors.push(`Richiesta browser esterna: ${url.hostname}`);
    return route.abort();
  }
  return route.continue();
});
// La ricerca dei listing (Anagrafica, Nuovo strumento) interroga Morningstar e la
// scheda legge la quotazione da Yahoo all'apertura: nei collaudi offline rispondono
// come senza rete, così il server non tenta connessioni (la guardia le conterebbe).
// La scheda resta sui prezzi in cache. Un page.route dei singoli controlli ha la precedenza.
const offline = route => route.fulfill({ status: 503, json: { detail: 'Fonte non raggiungibile nei collaudi offline.' } });
await context.route('**/api/cards/search?*', offline);
await context.route(/\/api\/cards\/[^/]+\/quote$/, offline);
async function api(method, path, data) {
  const response = await context.request.fetch(`${base}/api${path}`, { method, data });
  assert(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
  return response.status() === 204 ? null : response.json();
}
try {
  await page.goto(base);
  await page.locator('input[autocomplete="username"]').fill('invarianti');
  await page.locator('input[autocomplete="current-password"]').fill('invarianti-2026');
  await page.getByRole('button', { name: 'Accedi', exact: true }).click();
  await page.getByRole('link', { name: 'Strumenti', exact: true }).waitFor();
  if (process.env.MODEL_ALLOCATION_E2E_ONLY === '1') {
    await checkModelAllocation({ page, api, base, out });
  } else if (process.env.SERVICE_E2E_ONLY === '1') {
    await checkProfile({ page, api, base, out, browser, username: 'invarianti', password: 'invarianti-2026' });
    await checkAssistantAccess({ page, base, out, browser });
    await checkAssistantForUsers({ page, api, base, out, browser });
    await checkUsersAndProfiles({ page, api, base, out });
  } else if (process.env.DIAGNOSTICS_E2E_ONLY === '1') {
    const card = (await api('GET', '/cards')).results.find(c => c.instrument_type === 'etf' && c.currency === 'EUR');
    assert(card);
    await checkDiagnostics({ page, context, api, base, out, card });
    await checkRuntimeProviders({ page, context, api, base, out, card });
    await checkHoldingsPolicy({ page, context, api, base, out, card });
  } else if (process.env.FISCAL_DISPLAY_E2E_ONLY === '1') {
    await checkFiscalDisplay({ page, api, base, out });
  } else if (process.env.LEDGER_E2E_ONLY === '1') {
    await checkLedgers({ page, context, api, base, out });
    await checkPortfolioCategories({ page, context, api, base, out });
  } else if (process.env.IMPORT_SELECTION_E2E_ONLY === '1') {
    await checkImportSelection({ page, api, base, out });
  } else if (process.env.LISTING_E2E_ONLY === '1') {
    await checkCardLifecycle({ page, context, api, base, out });
  } else if (process.env.CMA_E2E_ONLY === '1') {
    await checkConstruction({ page, context, api, base, out });
  } else if (process.env.TAX_E2E_ONLY === '1') {
    await checkTax({ page, context, api, base, out });
    await checkAutomaticTax({ page, context, api, base, out });
    await checkFiscalDisplay({ page, api, base, out });
  } else if (process.env.AUTOMATION_E2E_ONLY === '1') {
    await checkAutomation({ page, context, api, base, out });
  } else if (process.env.PLAN_E2E_ONLY === '1') {
    await checkPlan({ page, api, base, out });
  } else if (process.env.TARGETS_E2E_ONLY === '1') {
    await checkTargetModels({ page, context, api, base, out });
  } else if (process.env.EQUIVALENTS_E2E_ONLY === '1') {
    await checkEquivalents({ page, api, base, out });
  } else if (process.env.CATEGORIES_E2E_ONLY === '1') {
    await checkPortfolioCategories({ page, context, api, base, out });
  } else if (process.env.COMPACT_UI_E2E_ONLY === '1') {
    const cards = (await api('GET', '/cards')).results;
    const card = cards.find(c => c.instrument_type === 'etf' && c.currency === 'EUR');
    const portfolio = (await api('GET', '/portfolios?kind=real')).results.find(p => p.position_count > 0);
    assert(card && portfolio, 'Fixture senza strumenti e portafoglio reale');
    await checkPortfolioCategories({ page, context, api, base, out });
    await checkOrganization({ page, context, api, base, out, card, portfolio });
    await checkHistory({ page, context, api, base, out });
    await checkImports({ page, context, api, base, out });
    await checkGuide({ page, context, api, base, out });
  } else if (process.env.WEALTH_E2E_ONLY === '1') {
    await checkWealthModes({ page, context, api, base, out });
  } else if (process.env.CRYPTO_E2E_ONLY === '1') {
    await checkCrypto({ page, context, api, base, out });
  } else if (process.env.PRICE_E2E_ONLY === '1') {
    await checkPriceProtection({ page, api, base, out });
  } else if (process.env.FACTOR_E2E_ONLY === '1') {
    const cards = (await api('GET', '/cards')).results;
    const card = cards.find(c => c.instrument_type === 'etf' && c.currency === 'EUR');
    const portfolio = (await api('GET', '/portfolios?kind=real')).results.find(p => p.position_count > 0);
    assert(card && portfolio, 'Fixture senza strumenti e portafoglio reale');
    await checkFactorData({ page, api, base, out, cards });
    await checkFactorAnalysis({ page, api, base, out, cards });
    await checkOrganization({ page, context, api, base, out, card, portfolio });
  } else {
  if (process.env.GUIDE_E2E_ONLY !== "1") {
  if (process.env.HISTORY_E2E_ONLY !== "1" && process.env.IMPORT_E2E_ONLY !== "1") {
  if (runs('base')) {
  await checkPortfolioCategories({ page, context, api, base, out });
  await checkLedgers({ page, context, api, base, out });
  await checkTargetModels({ page, context, api, base, out });
  await checkEquivalents({ page, api, base, out });
  await checkModelAllocation({ page, api, base, out });
  await checkTax({ page, context, api, base, out });
  await checkAutomaticTax({ page, context, api, base, out });
  await checkFiscalDisplay({ page, api, base, out });
  await checkConstruction({ page, context, api, base, out });
  await checkUiBasics({ page, context, base, out });
  await checkProfile({ page, api, base, out, browser, username: 'invarianti', password: 'invarianti-2026' });
  await checkAssistantAccess({ page, base, out, browser });
  await checkAssistantForUsers({ page, api, base, out, browser });
  await checkUsersAndProfiles({ page, api, base, out });
  const cards = (await api('GET', '/cards')).results;
  const card = cards.find(c => c.instrument_type === 'etf' && c.currency === 'EUR');
  assert(card, 'Fixture senza ETF in EUR');
  const account = await api('POST', '/accounts', { name: 'E2E conto', opening_balance: 10000 });
  const portfolio = await api('POST', '/portfolios', { name: 'E2E portafoglio', kind: 'real', account_id: account.id });
  await page.goto(`${base}/portfolios/real/${portfolio.id}`);
  await page.getByRole('button', { name: 'Operazioni', exact: true }).click();
  await openNewOperation(page);
  const form = page.locator('form.form-grid');
  await form.locator('input[role="combobox"]').first().fill(card.name);
  await page.getByRole('option').filter({ hasText: card.name }).click();
  await form.getByLabel('Data', { exact: true }).fill('2026-01-05');
  await form.getByLabel('Quantità', { exact: true }).fill('10');
  await form.getByLabel('Prezzo unitario', { exact: true }).fill('100');
  const creation = page.waitForResponse(r => r.url().endsWith(`/portfolios/${portfolio.id}/transactions`) && r.request().method() === 'POST');
  await form.getByRole('button', { name: 'Registra operazione', exact: true }).click();
  assert((await creation).ok(), 'Registrazione acquisto fallita');
  assert.equal((await api('GET', `/accounts/${account.id}`)).balance, 9000);
  const transactions = await api('GET', `/portfolios/${portfolio.id}/transactions`);
  assert.equal(transactions.total, 1);
  await rowAction(page.locator('tr[data-transaction-id]').first(), 'Modifica');
  await form.getByLabel('Quantità', { exact: true }).fill('20');
  await page.getByRole('button', { name: 'Annulla modifica', exact: true }).click();
  assert.equal((await api('GET', `/accounts/${account.id}`)).balance, 9000);
  assert.equal((await api('GET', `/portfolios/${portfolio.id}/transactions`)).results[0].quantity, 10);
  await page.screenshot({ path: join(out, 'e2e-transactions.png'), fullPage: true });
  await checkTransactionEntry({ page, context, api, base, out, card });

  await page.goto(`${base}/analysis`);
  await addToComparison(page, card.name);
  // La leva: la copia a 2× affianca l'originale e viaggia nella richiesta.
  const ticker = card.canonical_symbol ?? card.isin;
  await comparisonItemAction(page, ticker, 'Duplica a leva');
  await page.locator('.sel-chip').filter({ hasText: 'leva 2×' }).waitFor();
  const calculated = page.waitForResponse(r => r.url().endsWith('/analysis/compare'));
  await page.getByRole('button', { name: 'Calcola', exact: true }).click();
  const response = await calculated;
  assert(response.ok(), `Analisi ${response.status()}: ${await response.text()}`);
  const analysis = await response.json();
  assert(analysis.normalized_series?.length > 0, `Analisi senza serie: ${Object.keys(analysis)}`);
  assert.deepEqual(response.request().postDataJSON().instruments.map(item => item.leverage ?? 1), [1, 2]);
  assert.deepEqual(analysis.instruments.map(item => item.leverage), [1, 2]);
  assert(analysis.requested_symbols[1].endsWith(' 2×'), `Chiave con leva: ${analysis.requested_symbols}`);
  // La bozza dell'analisi sopravvive alla navigazione: senza la copia a leva le
  // verifiche successive trovano la selezione di sempre.
  await page.locator('.sel-chip').filter({ hasText: 'leva 2×' }).getByRole('button', { name: /^Azioni su / }).click();
  await page.getByRole('menuitem', { name: 'Togli dal confronto', exact: true }).click();
  await page.locator('.sel-chip').filter({ hasText: 'leva 2×' }).waitFor({ state: 'detached' });
  await page.screenshot({ path: join(out, 'e2e-analysis.png'), fullPage: true });

  const before = await api('GET', `/cards/${card.id}/prices/series?provider=morningstar`);
  const failure = await context.request.post(`${base}/api/cards/${card.id}/prices/refresh?force=true`);
  assert.equal(failure.status(), 400);
  assert.equal((await failure.json()).error_code, 'network');
  const after = await api('GET', `/cards/${card.id}/prices/series?provider=morningstar`);
  assert.deepEqual(after.points, before.points, 'Il guasto ha alterato la cache');
  assert((await api('GET', `/portfolios/${portfolio.id}/performance`)).totals.market_value > 0);

  await page.goto(`${base}/account`);
  const exportLink = page.getByRole('link', { name: 'Esporta i miei dati' });
  const exported = await context.request.get(new URL(await exportLink.getAttribute('href'), base).href);
  assert(exported.ok());
  assert((await exported.json()).portafogli.some(p => p.id === portfolio.id));
  const backup = await api('POST', '/admin/backups');
  const downloaded = await context.request.get(`${base}/api/admin/backups/${backup.filename}`);
  assert(downloaded.ok());
  assert((await downloaded.body()).subarray(0, 15).equals(Buffer.from('SQLite format 3')));
  await checkInstrumentCreation({ page, base, out });
  await checkPriceProtection({ page, api, base, out });
  await checkLayouts({ page, context, base, out, card, portfolio });
  await checkWealthModes({ page, context, api, base, out });
  }
  if (runs('analisi')) {
  // Parte da una fixture pulita: una scheda ETF in euro e il portafoglio reale
  // con posizioni della fixture, come nel collaudo COMPACT_UI.
  const cards = (await api('GET', '/cards')).results;
  const card = cards.find(c => c.instrument_type === 'etf' && c.currency === 'EUR');
  const portfolio = (await api('GET', '/portfolios?kind=real')).results.find(p => p.position_count > 0);
  assert(card && portfolio, 'Fixture senza strumenti e portafoglio reale');
  // Per prima: parte da un confronto vuoto.
  await checkEtfOverlap({ page, base, out, cards });
  await checkRegressions({ page, api, base, out, cards });
  await checkFactorData({ page, api, base, out, cards });
  await checkFactorAnalysis({ page, api, base, out, cards });
  await checkDiagnostics({ page, context, api, base, out, card });
  await checkHoldingsPolicy({ page, context, api, base, out, card });
  await checkRuntimeProviders({ page, context, api, base, out, card });
  await checkAutomation({ page, context, api, base, out });
  await checkCrypto({ page, context, api, base, out });
  // Prima dell'organizzazione, che finisce con un utente non amministratore.
  await checkPlan({ page, api, base, out });
  await checkOrganization({ page, context, api, base, out, card, portfolio });
  }
  }
  if (runs('registri') && process.env.IMPORT_E2E_ONLY !== "1") await checkHistory({ page, context, api, base, out });
  if (runs('registri') && process.env.HISTORY_E2E_ONLY !== "1") await checkImports({ page, context, api, base, out });
  }
  if (runs('registri') && process.env.HISTORY_E2E_ONLY !== "1" && process.env.IMPORT_E2E_ONLY !== "1") await checkGuide({ page, context, api, base, out });
  if (runs('registri') && process.env.HISTORY_E2E_ONLY !== "1" && process.env.IMPORT_E2E_ONLY !== "1" && process.env.GUIDE_E2E_ONLY !== "1") await checkCardLifecycle({ page, context, api, base, out });
  }
  assert.deepEqual(errors, [], 'Errori JavaScript o rete esterna');
  console.log(PART ? `E2E parte ${PART} OK.` : process.env.FISCAL_DISPLAY_E2E_ONLY === '1' ? 'E2E sintesi fiscale completato.' : process.env.LEDGER_E2E_ONLY === '1' ? 'E2E riquadri e registri completato.' : process.env.IMPORT_SELECTION_E2E_ONLY === '1' ? 'E2E aggregazione selezionata completato.' : process.env.TAX_E2E_ONLY === '1' ? 'E2E fiscalità completato: saldi, simulazioni, scenari, conflitti e layout.' : process.env.WEALTH_E2E_ONLY === '1' ? 'E2E viste patrimonio completato.' : process.env.PRICE_E2E_ONLY === '1' ? 'E2E prezzi completato.' : process.env.CRYPTO_E2E_ONLY === '1' ? 'E2E cripto completato.' : process.env.PLAN_E2E_ONLY === '1' ? 'E2E piano del profilo gestito completato.' : process.env.SERVICE_E2E_ONLY === '1' ? 'E2E pagine di servizio completato.' : process.env.GUIDE_E2E_ONLY === '1' ? 'E2E guida completato.' : process.env.IMPORT_E2E_ONLY === '1' ? 'E2E importazione completato.' : process.env.HISTORY_E2E_ONLY === '1' ? 'E2E cronologia completato.' : 'E2E OK: login, acquisto/saldo, annullamento modifica, analisi cache, guasto provider/cache intatta, export, backup e cronologia persistente.');
} catch (error) {
  await page.screenshot({ path: join(out, PART ? `e2e-failure-${PART}.png` : 'e2e-failure.png'), fullPage: true });
  throw error;
} finally {
  await browser.close();
}
