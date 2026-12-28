import assert from 'node:assert/strict';
import { join } from 'node:path';
import { themes, widths } from './coverage.mjs';

export async function checkRuntimeProviders({ page, context, api, base, out, card }) {
  await page.goto(`${base}/diagnostics?tab=test`);
  const panel = page.getByRole('region', { name: 'Test dei provider' });
  await panel.getByRole('button', { name: 'Esegui i test scelti' }).waitFor();
  const before = await api('GET', '/export/json');
  await panel.getByLabel('Borsa Italiana · obbligazioni', { exact: true }).uncheck();
  await panel.getByLabel('Borsa Italiana · certificati', { exact: true }).uncheck();
  await panel.getByLabel('Origine Morningstar / mstarpy', { exact: true }).selectOption('card');
  await panel.getByLabel('Cerca nelle schede salvate').fill(card.isin);
  await page.waitForFunction(id => [...document.querySelectorAll('select[aria-label="Scheda morningstar"] option')].some(el => el.value === id), card.id);
  await panel.getByLabel('Scheda morningstar', { exact: true }).selectOption(card.id);
  const creation = page.waitForResponse(r => r.url().endsWith('/diagnostics/runtime-tests') && r.request().method() === 'POST');
  await panel.getByRole('button', { name: 'Esegui i test scelti' }).click();
  const created = await creation;
  assert.equal(created.status(), 202);
  const run = await created.json();
  const duplicate = await context.request.post(`${base}/api/admin/diagnostics/runtime-tests`, { data: { selections: [{ kind:'yahoo', identifier:'AAPL' }] } });
  assert.equal(duplicate.status(), 409);
  await page.reload();
  await panel.locator('.runtime-outcome-ko').getByText(/^Prova fallita:/).waitFor();
  // La catena dei passi: Yahoo riuscito, Morningstar con il passo fallito.
  await panel.locator('.prov-chain').filter({ hasText: 'Yahoo' }).locator('.stepx-ok').first().waitFor();
  await panel.locator('.prov-chain').filter({ hasText: 'Morningstar' }).locator('.stepx-ko').first().waitFor();
  await panel.getByRole('button', { name: 'Anteprima dei dati' }).click();
  await panel.locator('.prov-details li').first().waitFor();
  assert.equal(await panel.getByLabel('Esecuzioni recenti', { exact: true }).inputValue(), run.id);
  const result = await api('GET', `/admin/diagnostics/runtime-tests/${run.id}`);
  assert.equal(result.steps.find(s => s.id === 'morningstar.history').result.code, 'authentication');
  assert.equal(result.steps.find(s => s.id === 'yahoo.history').status, 'passed');
  const download = await context.request.get(new URL(await panel.getByRole('link', { name: 'Report della prova' }).getAttribute('href'), base).href);
  assert(download.ok());
  assert.equal((await download.json()).run.id, run.id);
  const after = await api('GET','/export/json');
  delete before.esportato_il; delete after.esportato_il;
  assert.deepEqual(after, before, 'I test hanno modificato i dati applicativi');
  const events = await api('GET', `/admin/diagnostics/events?reference=${run.id}`);
  assert(events.events.some(e => e.event === 'runtime.completed'));

  for (const width of widths([1440, 375, 320])) {
    await page.setViewportSize({ width, height: 950 });
    for (const theme of themes(['light', 'dark'])) {
      await page.evaluate(value => { document.documentElement.dataset.theme = value; }, theme);
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Overflow runtime a ${width}`);
      await page.screenshot({ path: join(out, `runtime-${width}-${theme}.png`), fullPage: true, animations: 'disabled' });
    }
  }
  await page.setViewportSize({ width:1440,height:1000 });
  await page.evaluate(() => { delete document.documentElement.dataset.theme; });
  const next = page.waitForResponse(r => r.url().endsWith('/diagnostics/runtime-tests') && r.request().method() === 'POST');
  await panel.getByRole('button', { name: 'Esegui i test scelti' }).click();
  assert.equal((await next).status(), 202);
  await panel.getByRole('button', { name: 'Interrompi', exact: true }).click();
  await panel.locator('.runtime-outcome').getByText(/^Prova interrotta/).waitFor();
  await panel.getByRole('link', { name: 'Eventi della prova' }).click();
  await page.locator('.diagnostics-event').first().waitFor();
  assert.equal(new URL(page.url()).searchParams.get('tab'), 'eventi');
  console.log('Test runtime OK: selezione scheda, esecuzione, errore parziale, reload, annullamento, report, DB invariato e layout 1440/375/320.');
}
