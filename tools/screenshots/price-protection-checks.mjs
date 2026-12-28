import assert from 'node:assert/strict';
import { join } from 'node:path';
import { widths } from './coverage.mjs';

export async function checkPriceProtection({ page, api, base, out }) {
  const cards = (await api('GET', '/cards')).results;
  const card = cards.find(c => c.name === 'Collaudo prezzo manuale');
  assert(card, 'Scheda isolata del collaudo prezzi non disponibile');
  await page.goto(`${base}/instruments/${card.id}`);
  const prices = page.getByRole('navigation', { name: 'Sezioni dello strumento' }).getByRole('button', { name: /^Prezzi/ });
  await prices.click();
  // I prezzi manuali stanno in una tabella; il modulo si apre nel pannello laterale.
  await page.getByRole('button', { name: 'Aggiungi prezzo', exact: true }).click();
  const section = page.locator('dialog.side-panel');
  await section.getByLabel('Data', { exact: true }).fill('2026-01-05');
  await section.getByLabel('Prezzo (es. 98,75)', { exact: true }).fill('0');
  await section.getByLabel(/^Nota/).fill('Rimborso dalla contabile');
  const saved = page.waitForResponse(r => r.url().endsWith(`/cards/${card.id}/prices/manual`) && r.request().method() === 'POST');
  await section.getByRole('button', { name: 'Registra prezzo', exact: true }).click();
  const response = await saved;
  assert.equal(response.status(), 200, await response.text());
  assert.equal((await response.json()).price, 0);
  assert.equal((await response.json()).note, 'Rimborso dalla contabile');
  await page.getByText(/Prezzo manuale registrato.*Prezzo manuale zero/).waitFor();
  // Il prezzo si rivede nella tabella dei prezzi manuali e fra le fonti.
  const manualCard = page.locator('section.card').filter({ has: page.getByRole('heading', { name: 'Prezzi manuali' }) });
  await manualCard.getByRole('cell', { name: '05/01/2026', exact: true }).waitFor();
  await manualCard.getByRole('cell', { name: 'Rimborso dalla contabile', exact: true }).waitFor();
  const sources = await api('GET', `/cards/${card.id}/prices/sources`);
  assert(sources.sources.some(s => s.provider === 'manual' && s.row_count === 1));
  const coverage = await api('GET', `/instruments/prices/coverage?provider=manual&symbol=${card.id}`);
  assert.equal(coverage.row_count, 1);
  assert.equal(coverage.last_valid_date, '2026-01-05');
  assert(coverage.last_attempt_at && coverage.last_success_at);
  for (const width of widths([1440, 375])) {
    await page.setViewportSize({ width, height: 1000 });
    await page.screenshot({ path: join(out, `price-protection-${width}.png`), fullPage: true });
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Overflow prezzi a ${width}`);
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  const partial = cards.find(c => c.name === 'Collaudo prezzi mancanti');
  assert(partial);
  await page.goto(`${base}/instruments/${partial.id}`);
  await page.getByRole('navigation', { name: 'Sezioni dello strumento' }).getByRole('button', { name: /^Prezzi/ }).click();
  const refreshed = page.waitForResponse(r => r.url().includes(`/cards/${partial.id}/prices/refresh`) && r.request().method() === 'POST');
  await page.getByRole('button', { name: 'Aggiorna prezzi', exact: true }).first().click();
  const refreshedResponse = await refreshed;
  assert(refreshedResponse.ok(), await refreshedResponse.text());
  assert.equal((await refreshedResponse.json()).results[0].rows_skipped, 2);
  const report = page.getByRole('region', { name: 'Esito aggiornamento prezzi' });
  await page.getByText(/Aggiornamento completato con avvisi/).waitFor();
  assert.match(await report.innerText(), /saltate per prezzi mancanti 2/);
  const partialCoverage = await api('GET', '/instruments/prices/coverage?provider=borsaitaliana&symbol=IT0000000098');
  assert.equal(partialCoverage.row_count, 2);
  assert.equal(partialCoverage.last_valid_date, '2026-01-06');
  for (const width of widths([1440, 375, 320])) {
    await page.setViewportSize({ width, height: 1000 });
    await report.scrollIntoViewIfNeeded();
    await page.screenshot({ path: join(out, `price-missing-${width}.png`), fullPage: true });
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Overflow prezzi mancanti a ${width}`);
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  const account = await api('POST', '/accounts', { name: 'Collaudo prezzi mancanti', opening_balance: 10000 });
  const portfolio = await api('POST', '/portfolios', { name: 'Collaudo prezzi mancanti', kind: 'real', account_id: account.id });
  await api('POST', `/portfolios/${portfolio.id}/transactions`, { card_id: partial.id, type: 'buy', trade_date: '2026-01-05', quantity: 1000, price: 100 });
  await page.goto(`${base}/portfolios/real/${portfolio.id}`);
  // Un solo "Aggiorna prezzi": i prezzi storici stanno nel suo menu.
  await page.getByRole('button', { name: 'Altri aggiornamenti', exact: true }).click();
  await page.getByRole('menuitem', { name: /^Prezzi storici/ }).click();
  const force = page.getByRole('button', { name: 'Riscarica comunque', exact: true });
  await force.waitFor();
  await force.click();
  const panel = page.locator('.refresh-panel');
  await panel.getByText('nessuna novità con avvisi', { exact: true }).waitFor();
  assert.match(await panel.innerText(), /saltate per prezzi mancanti 2/);
  assert.match(await panel.innerText(), /0?6\/0?1\/2026/);
  for (const width of widths([1440, 375, 320])) {
    await page.setViewportSize({ width, height: 1000 });
    await panel.scrollIntoViewIfNeeded();
    await page.screenshot({ path: join(out, `price-missing-panel-${width}.png`), fullPage: true });
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Overflow pannello prezzi mancanti a ${width}`);
    if (width <= 540) assert(await panel.locator('.table-scroll').evaluate(el => el.scrollWidth <= el.clientWidth + 1), `Dettagli prezzi tagliati a ${width}`);
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  console.log('Protezioni prezzi OK: zero manuale esplicito, avviso, copertura e timestamp separati.');
}
