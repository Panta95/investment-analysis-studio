import assert from 'node:assert/strict';
import { join } from 'node:path';
import { openFactorConfig, pick, themes, widths } from './coverage.mjs';

const VIEWS = [['Risultati', 'results'], ['Contributi', 'contributions'], ['Scenari', 'scenarios'], ['Affidabilità', 'reliability']];
const calculation = request => request.method() === 'POST' && /\/api\/factor-analysis(\/scenarios)?$/.test(new URL(request.url()).pathname);

export async function checkFactorViews({ page, base, out, result, model }) {
  const nav = page.getByRole('navigation', { name: "Risultati dell'analisi fattoriale" });
  const tab = name => nav.getByRole('button', { name: new RegExp(`^${name}`) });
  const scenarios = page.getByRole('region', { name: 'Scenari', exact: true });
  let requests = 0;
  const count = request => { if (calculation(request)) requests++; };
  page.on('request', count);
  assert(!await page.locator('dialog.side-panel').isVisible(), 'Pannello non richiuso dopo il calcolo');

  async function selected(name, value) {
    await page.waitForFunction(expected => document.querySelector('[aria-label="Risultati dell\'analisi fattoriale"] [aria-current="page"]')?.textContent?.startsWith(expected), name);
    const visible = await Promise.all(VIEWS.map(([label]) => page.getByRole('region', { name: label, exact: true }).isVisible()));
    assert.deepEqual(visible, VIEWS.map(([label]) => label === name), 'Più schede esposte contemporaneamente');
    assert.equal(new URL(page.url()).searchParams.get('portfolio'), result.configuration.portfolio_id);
    if (value) assert.equal(new URL(page.url()).searchParams.get('view'), value);
  }
  await selected('Risultati');
  // Un solo avviso in cima; gli altri in Affidabilità.
  assert(await page.locator('.warn-strip').count() <= 1, 'Più strisce di avviso in cima');
  await tab('Contributi').click();
  await selected('Contributi', 'contributions');
  await tab('Scenari').click();
  await selected('Scenari', 'scenarios');
  const compare = scenarios.getByRole('switch', { name: 'Confronta con un modello' });
  if (await compare.getAttribute('aria-checked') !== 'true') await compare.click();
  await scenarios.getByLabel('Modello da confrontare', { exact: true }).selectOption(model.id);
  await scenarios.getByRole('switch', { name: /^Shock ipotetici/ }).click();
  const firstShock = scenarios.getByRole('textbox', { name: /^Shock / }).first();
  await firstShock.fill('-12,5');
  await tab('Risultati').click();
  await selected('Risultati', 'results');
  await page.goBack();
  await selected('Scenari', 'scenarios');
  assert.equal(await firstShock.inputValue(), '-12,5');
  assert.equal(await scenarios.getByLabel('Modello da confrontare', { exact: true }).inputValue(), model.id);
  await page.goForward();
  await selected('Risultati', 'results');

  for (const theme of themes(['light', 'dark'])) {
    await page.evaluate(value => { document.documentElement.dataset.theme = value; }, theme);
    for (const width of widths([1440, 375, 320])) {
      await page.setViewportSize({ width, height: 950 });
      for (const [name, value] of VIEWS) {
        await tab(name).click();
        await selected(name, value);
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${name}: overflow a ${width}`);
        await page.locator('.fa-page').screenshot({ path: join(out, `factor-view-${value}-${theme}-${width}.png`) });
      }
    }
  }
  await tab('Affidabilità').click();
  const reliability = page.getByRole('region', { name: 'Affidabilità', exact: true });
  assert(await reliability.getByRole('img', { name: 'Residui per periodo' }).isVisible());
  await reliability.getByText('Metodo, limiti e avvertenze', { exact: true }).click();
  assert((await reliability.locator('.fa-notes li').count()) > 1, 'Avvertenze mancanti in Affidabilità');
  assert.equal(requests, 0, 'Un cambio scheda ha richiesto un nuovo calcolo');
  page.off('request', count);
  await tab('Risultati').click();
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.evaluate(() => { document.documentElement.dataset.theme = 'light'; });
  console.log('Schede fattoriali OK: una scheda visibile, URL, Indietro/Avanti, stato degli scenari conservato, un solo avviso in cima e nessun ricalcolo.');
}

export async function checkFactorViewLinks({ page, base, portfolioId, benchmarkId, calculate }) {
  const nav = page.getByRole('navigation', { name: "Risultati dell'analisi fattoriale" });
  await page.goto(`${base}/analysis/factor-models?portfolio=${portfolioId}#factor-scenarios`);
  const panel = await openFactorConfig(page);
  assert.equal(await page.locator('.fa-body').count(), 0);
  await pick(panel, 'Tipo di modello', 'Un benchmark');
  await panel.getByLabel('Fonte fattore 1', { exact: true }).selectOption(`card:${benchmarkId}`);
  await calculate();
  assert.equal(await nav.getByRole('button', { name: 'Scenari', exact: true }).getAttribute('aria-current'), 'page', 'Link precedente non apre Scenari');
  let requests = 0;
  const count = request => { if (calculation(request)) requests++; };
  page.on('request', count);
  await page.reload();
  await page.getByRole('button', { name: 'Modifica', exact: true }).waitFor();
  assert.equal(await page.locator('.fa-body').count(), 0, 'F5 mostra risultati senza ricalcolo');
  await openFactorConfig(page);
  assert.equal(await panel.getByLabel('Fonte fattore 1', { exact: true }).inputValue(), `card:${benchmarkId}`);
  await panel.getByRole('button', { name: 'Annulla', exact: true }).click();
  assert.equal(requests, 0, 'F5 avvia un calcolo implicito');
  page.off('request', count);
  await page.goto(`${base}/analysis/factor-models?portfolio=${portfolioId}&view=unknown`);
  await page.getByRole('button', { name: 'Modifica', exact: true }).waitFor();
  await page.locator('.page-head-actions button.button-primary:not([disabled])').waitFor();
  await calculate();
  assert.equal(await nav.getByRole('button', { name: 'Risultati', exact: true }).getAttribute('aria-current'), 'page', 'Scheda sconosciuta senza ripiego');
  console.log('Link fattoriali OK: vecchi collegamenti, F5 senza risultati superati, bozza conservata e scheda sconosciuta.');
}
