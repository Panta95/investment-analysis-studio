import assert from 'node:assert/strict';
import { join } from 'node:path';
import { themes, widths } from './coverage.mjs';

export async function checkFactorData({ page, api, base, out, cards }) {
  await page.goto(`${base}/analysis/factors`);
  await page.getByRole('heading', { name: /^Dati e fonti/, level: 1 }).waitFor();
  await page.locator('.fd-page:not([data-loading])').waitFor();
  async function refresh(button, provider, expected = 200) {
    const pending = page.waitForResponse(r => r.url().endsWith(`/factor-series/providers/${provider}/refresh`));
    await page.getByRole('button', { name: button, exact: true }).click();
    const response = await pending;
    assert.equal(response.status(), expected, await response.text());
    // Dopo l'aggiornamento la pagina rilegge catalogo e usi e riabilita i comandi.
    await page.locator(`button[aria-label="${button}"]:not(:disabled)`).waitFor();
    return response.json();
  }
  await refresh('Aggiorna BCE · €STR composto', 'ecb_estr');
  const french = await refresh('Aggiorna Kenneth French · cinque fattori', 'french_developed');
  assert.equal(french.series.length, 6);
  const before = await api('GET', '/factor-series');
  await refresh('Aggiorna Kenneth French · cinque fattori', 'french_developed', 400);
  await page.getByRole('alert').filter({ hasText: 'Cinque fattori French' }).waitFor();
  assert.deepEqual(await api('GET', '/factor-series'), before, 'Il guasto ha modificato il catalogo');
  // Il menu di "Aggiorna tutte le fonti" ha una voce per fonte.
  await page.getByRole('button', { name: 'Scegli che cosa aggiornare', exact: true }).click();
  for (const name of ['€STR composto', 'Cinque fattori French', 'Momentum French', 'Cambio USD/EUR']) {
    await page.getByRole('menuitem', { name: new RegExp(`^${name}`) }).waitFor();
  }
  await page.keyboard.press('Escape');
  // Le serie French stanno nel loro gruppo, nell'ordine del modello.
  const names = await page.locator('.fd-series-table tr[data-series^="french-"] td:first-child b').allTextContents();
  assert.deepEqual(names.slice(0, 2), ['Mkt-RF · mercato', 'SMB · dimensione']);

  await page.getByRole('button', { name: 'Importa CSV', exact: true }).click();
  const form = page.locator('.fd-import');
  await form.getByLabel('Nome', { exact: true }).fill('E2E monetario EUR');
  await form.getByLabel('Fonte dei dati', { exact: true }).fill('Fixture monetaria E2E');
  await form.getByRole('combobox', { name: /^Che cos'è/ }).selectOption('risk_free_index');
  function csv(rate) {
    const lines = ['date,value'];
    const start = Date.parse('2019-10-01T00:00:00Z');
    for (let stamp = start; stamp <= Date.parse('2026-06-30T00:00:00Z'); stamp += 86400000) {
      const day = new Date(stamp);
      if (day.getUTCDay() !== 0 && day.getUTCDay() !== 6) lines.push(`${day.toISOString().slice(0, 10)},${100 * Math.exp(rate * (stamp - start) / (86400000 * 365))}`);
    }
    return lines.join('\n');
  }
  // L'anteprima parte da sola poco dopo l'ultima modifica: si aspetta la risposta.
  async function preview(action, expected = 200) {
    const pending = page.waitForResponse(r => r.url().endsWith('/factor-series/import/preview'));
    await action();
    const response = await pending;
    assert.equal(response.status(), expected, await response.text());
  }
  const saveButton = (label) => page.getByRole('button', { name: label, exact: true });
  async function save(label) {
    await saveButton(label).and(page.locator(':not(:disabled)')).waitFor();
    const pending = page.waitForResponse(r => r.url().endsWith('/factor-series/import'));
    await saveButton(label).click();
    const response = await pending;
    assert.equal(response.status(), 200, await response.text());
    await page.getByRole('button', { name: 'Esporta JSON', exact: true }).waitFor();
    return response.json();
  }
  await preview(() => form.getByLabel('File CSV UTF-8', { exact: true }).setInputFiles({
    name: 'monetario.csv', mimeType: 'text/csv', buffer: Buffer.from(csv(0.02)),
  }));
  assert(await page.evaluate(() => document.querySelector('.fd-import textarea[aria-label="Contenuto CSV"]')?.value.startsWith('date,value\n2019-10-01')));
  await form.getByRole('table').getByText('Come lo leggo').waitFor();
  await form.locator('summary').filter({ hasText: 'Altri dettagli' }).click();
  await preview(async () => {
    await form.getByLabel('Contenuto CSV', { exact: true }).fill(`${csv(0.02)}\n2026-06-30,999`);
    assert(await saveButton('Salva come nuova serie').isDisabled(), 'Anteprima obsoleta ancora salvabile');
  }, 400);
  await form.getByRole('alert').waitFor();
  await preview(() => form.getByLabel('Contenuto CSV', { exact: true }).fill(csv(0.02)));
  for (const width of widths([1440, 375, 320])) {
    await page.setViewportSize({ width, height: 950 });
    await form.scrollIntoViewIfNeeded();
    const fits = await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
    assert(fits, `Import CSV ${width}: overflow`);
    await form.screenshot({ path: join(out, `factor-import-${width}.png`) });
  }
  const first = await save('Salva come nuova serie');
  await page.getByRole('button', { name: 'Nuova revisione da CSV', exact: true }).click();
  await form.locator('summary').filter({ hasText: 'Altri dettagli' }).click();
  await preview(() => form.getByLabel('Contenuto CSV', { exact: true }).fill(csv(0.021)));
  const second = await save('Salva la nuova revisione');
  assert.equal(second.current_revision.version, 2);
  // Con due revisioni il dettaglio sceglie quale mostrare; l'esportazione è quella mostrata.
  const pick = page.getByLabel('Revisione visualizzata', { exact: true });
  await pick.selectOption(first.current_revision.id);
  await page.locator('.fd-revisions tr.fd-revision-shown').filter({ hasText: /^1/ }).waitFor();
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Esporta JSON', exact: true }).click();
  await (await download).saveAs(join(out, 'factor-revision-export.json'));
  // Una serie importata e non usata si può eliminare; quelle pubbliche no.
  assert(await page.getByRole('button', { name: 'Elimina', exact: true }).isEnabled());
  for (const theme of themes(['light', 'dark'])) {
    await page.evaluate(value => { document.documentElement.dataset.theme = value; }, theme);
    for (const width of widths([1440, 375, 320])) {
      await page.setViewportSize({ width, height: 950 });
      const fits = await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
      assert(fits, `Catalogo ${theme} ${width}: overflow`);
      await page.screenshot({ path: join(out, `factor-catalog-${theme}-${width}.png`), fullPage: true });
    }
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.evaluate(() => { document.documentElement.dataset.theme = 'light'; });
  const portfolio = await api('POST', '/portfolios', { name: 'E2E rendimenti in eccesso', kind: 'real' });
  const assets = cards.filter(c => c.instrument_type === 'etf' && c.currency === 'EUR');
  await api('POST', `/portfolios/${portfolio.id}/transactions`, { card_id: assets[0].id, type: 'buy', trade_date: '2019-01-02', quantity: 100, price: 100 });
  await page.goto(`${base}/portfolios/real/${portfolio.id}`);
  await page.getByRole('button', { name: 'Andamento', exact: true }).click();
  const regression = page.locator('.regression-panel');
  await regression.locator('summary').first().click();
  // Il benchmark della regressione è quello dell'andamento, salvato sul portafoglio.
  const benchmarkSaved = page.waitForResponse(r => r.url().endsWith(`/portfolios/${portfolio.id}`) && r.request().method() === 'PATCH');
  await page.getByLabel('Confronta con', { exact: true }).selectOption(`card:${assets[1].id}`);
  assert((await benchmarkSaved).ok(), 'Benchmark non salvato');
  await page.waitForFunction(() => document.querySelector('.regression-panel .fold-aside')?.textContent.startsWith('contro '));
  await regression.getByLabel('Riferimento monetario EUR').selectOption(first.id);
  await regression.getByLabel('Al', { exact: true }).fill('2026-06-30');
  const pending = page.waitForResponse(r => r.url().endsWith(`/portfolios/${portfolio.id}/regression`));
  await regression.getByRole('button', { name: 'Calcola', exact: true }).click();
  const response = await pending;
  assert.equal(response.status(), 200, await response.text());
  const result = await response.json();
  assert.equal(result.return_basis, 'excess_returns');
  assert.equal(result.risk_free.revision.id, second.current_revision.id);
  assert(result.sample.every(row => Math.abs(row.portfolio_excess_return - (row.portfolio_return - row.risk_free_return)) < 1e-12));
  await regression.locator('.reg-says', { hasText: '(alfa)' }).waitFor();
  await regression.screenshot({ path: join(out, 'factor-excess-regression.png') });
  console.log('Fattori E2E OK: fonti, guasto/cache intatta, anteprima, duplicati, import/versioni, export, layout e regressione in eccesso.');
}
