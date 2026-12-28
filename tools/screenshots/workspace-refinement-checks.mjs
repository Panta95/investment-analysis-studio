import assert from 'node:assert/strict';
import { join } from 'node:path';
import { addToComparison, openFactorConfig, pick, themes, widths } from './coverage.mjs';

export async function checkWorkspaceRefinements({ page, api, base, out, portfolio }) {
  async function capture(name) {
    await page.waitForLoadState('networkidle');
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Overflow: ${name}`);
    await page.screenshot({ path: join(out, `refinements-${name}.png`), fullPage: true });
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`${base}/analysis/factor-models?portfolio=${portfolio.id}`);
  let panel = await openFactorConfig(page);
  await pick(panel, 'Che cosa analizzare', 'La composizione di oggi');
  await pick(panel, 'Tipo di modello', 'Multi-asset');
  const cards = (await api('GET', '/cards?status=active&limit=200')).results.filter(c => ['etf', 'fund', 'stock', 'index'].includes(c.instrument_type));
  assert(cards.length >= 2);
  await panel.getByLabel('Fonte fattore 1', { exact: true }).selectOption(`card:${cards[0].id}`);
  await panel.getByLabel('Fonte fattore 2', { exact: true }).selectOption(`card:${cards[1].id}`);
  await panel.getByLabel('Ruolo 2', { exact: true }).selectOption('credit');
  await pick(panel, 'Rendimenti', 'Settimanali');
  await panel.getByLabel('Finestra mobile', { exact: true }).selectOption('156');
  await panel.getByLabel('Dal', { exact: true }).fill('2021-01-01');
  await panel.getByLabel('Al', { exact: true }).fill('2026-06-30');
  await panel.getByLabel('Ribilanciamento simulato', { exact: true }).selectOption('none');
  const monetary = panel.getByLabel('Riferimento monetario', { exact: true });
  if (await monetary.locator('option').count() > 1) await monetary.selectOption(await monetary.locator('option').nth(1).getAttribute('value'));
  await panel.getByRole('button', { name: 'Applica senza calcolare', exact: true }).click();
  const stored = () => page.evaluate(() => JSON.parse(sessionStorage.getItem(Object.keys(sessionStorage).find(key => key.startsWith('investimenti:factor-draft:')))));
  const before = await stored();
  assert.equal(before.request.rolling_window, 156);
  let calculations = 0;
  const listener = request => { if (new URL(request.url()).pathname === '/api/factor-analysis' && request.method() === 'POST') calculations++; };
  page.on('request', listener);
  await page.reload();
  panel = await openFactorConfig(page);
  assert.deepEqual(await stored(), before, 'Parametri o revisioni cambiati dopo F5');
  assert.equal(await panel.getByLabel('Portafoglio da analizzare', { exact: true }).inputValue(), portfolio.id);
  assert.equal(await panel.getByRole('group', { name: 'Che cosa analizzare' }).getByRole('button', { name: 'La composizione di oggi' }).getAttribute('aria-pressed'), 'true');
  assert.equal(await panel.getByLabel('Fonte fattore 2', { exact: true }).inputValue(), `card:${cards[1].id}`);
  assert.equal(await panel.getByLabel('Finestra mobile', { exact: true }).inputValue(), '156');
  assert.equal(await panel.getByLabel('Dal', { exact: true }).inputValue(), '2021-01-01');
  await capture('factor-reloaded');
  await panel.getByRole('button', { name: 'Annulla', exact: true }).click();
  assert.equal(await page.locator('.fa-body').count(), 0);
  assert.equal(calculations, 0, 'Ricalcolo automatico durante il ripristino');
  page.off('request', listener);
  // Anche i controlli di French restano coerenti dopo il reload.
  panel = await openFactorConfig(page);
  await pick(panel, 'Tipo di modello', 'Azioni · French');
  await panel.getByRole('switch', { name: 'Includi momentum (WML)' }).click();
  await panel.getByRole('button', { name: 'Applica senza calcolare', exact: true }).click();
  await page.reload();
  panel = await openFactorConfig(page);
  assert.equal(await panel.getByRole('group', { name: 'Tipo di modello' }).getByRole('button', { name: 'Azioni · French' }).getAttribute('aria-pressed'), 'true');
  assert.equal(await panel.getByRole('group', { name: 'Valuta di analisi' }).getByRole('button', { name: 'USD' }).getAttribute('aria-pressed'), 'true');
  assert.equal(await panel.getByRole('switch', { name: 'Includi momentum (WML)' }).getAttribute('aria-checked'), 'false');
  await panel.getByRole('button', { name: 'Annulla', exact: true }).click();

  const models = (await api('GET', '/portfolios')).results.filter(p => p.kind !== 'real');
  assert(models.length);
  const model = models.find(p => p.position_count > 0);
  assert(model);
  // Un link a un altro portafoglio prevale sulla bozza ripristinata.
  await page.goto(`${base}/analysis/factor-models?portfolio=${model.id}&perspective=model`);
  panel = await openFactorConfig(page);
  assert.equal(await panel.getByLabel('Portafoglio da analizzare', { exact: true }).inputValue(), model.id);
  assert(await panel.getByText('La simulazione del modello', { exact: true }).isVisible());
  assert.equal(await panel.getByRole('group', { name: 'Tipo di modello' }).getByRole('button', { name: 'Un benchmark' }).getAttribute('aria-pressed'), 'true');
  await panel.getByRole('button', { name: 'Annulla', exact: true }).click();

  await page.goto(`${base}/analysis`);
  await page.locator('.sel-chip').first().waitFor();
  const bar = page.getByRole('region', { name: 'Selezione del confronto' });
  // Copertura e aggiornamento di una voce stanno nel suo menu, in un pannello.
  await bar.locator('.sel-chip').first().getByRole('button', { name: /^Azioni su / }).click();
  await page.getByRole('menuitem', { name: 'Copertura e aggiornamento', exact: true }).click();
  const coverage = page.locator('dialog.side-panel');
  assert(await coverage.getByRole('button', { name: /^Aggiorna i prezzi di / }).first().isVisible());
  await coverage.getByRole('button', { name: 'Chiudi', exact: true }).click();
  await coverage.waitFor({ state: 'detached' });
  await addToComparison(page, model.name);
  await page.getByRole('button', { name: `Azioni su ${model.name}`, exact: true }).click();
  await page.getByRole('menuitem', { name: /^Mostra le posizioni/ }).click();
  // Restare con un solo modello è una selezione valida, senza messaggi da lista vuota.
  while (await bar.locator('.sel-chip').filter({ hasNotText: model.name }).count()) {
    await bar.locator('.sel-chip').filter({ hasNotText: model.name }).first().getByRole('button', { name: /^Azioni su / }).click();
    await page.getByRole('menuitem', { name: 'Togli dal confronto', exact: true }).click();
  }
  await page.reload();
  await bar.locator('.sel-chip').filter({ hasText: model.name }).waitFor();
  assert.equal(await bar.locator('.sel-chip').count(), 1);
  await page.getByRole('button', { name: `Azioni su ${model.name}`, exact: true }).click();
  await page.getByRole('menuitem', { name: /^Nascondi le posizioni/ }).waitFor();
  await page.keyboard.press('Escape');
  assert.equal(await page.getByText('Aggiungi almeno uno strumento', { exact: false }).count(), 0);
  const calculation = page.waitForResponse(r => new URL(r.url()).pathname === '/api/analysis/compare' && r.request().method() === 'POST');
  await bar.getByRole('button', { name: 'Calcola', exact: true }).click();
  const response = await calculation;
  assert(response.ok(), await response.text());
  const body = await response.json();
  assert(body.instruments.some(item => item.provider === 'composite'));
  assert(response.request().postDataJSON().portfolios[0].include_components, 'Posizioni del modello non richieste');

  const longName = 'Modello di investimento globale con azioni obbligazioni e liquidità per obiettivi di lungo periodo';
  const extra = await api('POST', '/portfolios', { name: longName, description: 'Descrizione estesa per verificare la leggibilità su uno schermo piccolo.', kind: 'benchmark', allocation_mode: 'weight' });
  try {
    for (const width of widths([1440, 375, 320])) {
      await page.setViewportSize({ width, height: 900 });
      for (const colorScheme of themes(['light', 'dark'])) {
        await page.emulateMedia({ colorScheme });
        await page.goto(`${base}/analysis`);
        await page.locator('.sel-chip').first().waitFor();
        await capture(`selection-${width}-${colorScheme}`);
        await page.getByRole('region', { name: 'Selezione del confronto' }).getByRole('button', { name: 'Aggiungi', exact: true }).click();
        await page.getByRole('region', { name: 'Archivio, modelli e portafogli' }).getByText(longName).waitFor();
        await capture(`catalogue-${width}-${colorScheme}`);
        await page.keyboard.press('Escape');
        await page.locator('dialog.side-panel').waitFor({ state: 'detached' });
        await page.goto(`${base}/models`);
        const row = page.locator('.models-table tbody tr').filter({ hasText: longName });
        await row.waitFor();
        // La tabella scorre dentro la sua cornice, la pagina mai di lato.
        const size = await page.evaluate(() => ({ width: innerWidth, scroll: document.documentElement.scrollWidth }));
        assert(size.scroll <= size.width, `Modelli: la pagina scorre di lato ${JSON.stringify(size)}`);
        const name = await row.getByRole('link', { name: longName, exact: true }).boundingBox();
        assert(name.x >= 0, 'Nome del modello fuori schermo');
        // Il menu ⋯ della riga si apre da tastiera; Elimina chiede conferma.
        const menu = row.getByRole('button', { name: `Azioni · ${longName}`, exact: true });
        await menu.focus();
        await page.keyboard.press('Enter');
        await page.getByRole('menuitem', { name: 'Elimina' }).click();
        await page.getByRole('alertdialog').getByRole('button', { name: 'Annulla', exact: true }).click();
        assert.equal(await page.locator('.models-table tbody tr').filter({ hasText: longName }).count(), 1);
        await capture(`models-${width}-${colorScheme}`);
      }
    }
  } finally { await api('DELETE', `/portfolios/${extra.id}`); }
  await page.emulateMedia({ colorScheme: 'light' });
  console.log('Rifiniture OK: F5 fattoriale, revisioni, French, link contestuali, selezione di soli modelli, catalogo compatto e lista modelli senza scroll laterale.');
}
