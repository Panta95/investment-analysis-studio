import assert from 'node:assert/strict';
import { join } from 'node:path';
import { themes, widths } from './coverage.mjs';

// Uses the frozen real market series in the sandbox, never an external provider.
export async function checkRegressions({ page, api, base, out, cards }) {
  const assets = cards.filter(card => card.instrument_type === 'etf' && card.currency === 'EUR');
  assert(assets.length >= 2, 'Servono due serie ETF EUR nella fixture');
  const portfolio = await api('POST', '/portfolios', { name: 'E2E regressioni', kind: 'real' });
  await api('POST', `/portfolios/${portfolio.id}/transactions`, {
    card_id: assets[0].id, type: 'buy', trade_date: '2019-01-02', quantity: 100, price: 100,
  });
  await page.goto(`${base}/portfolios/real/${portfolio.id}`);
  await page.getByRole('button', { name: 'Andamento', exact: true }).click();
  const panel = page.locator('.regression-panel');
  await panel.locator('summary').first().click();
  // Il benchmark della regressione è quello dell'andamento, salvato sul portafoglio.
  const benchmarkSaved = page.waitForResponse(r => r.url().endsWith(`/portfolios/${portfolio.id}`) && r.request().method() === 'PATCH');
  await page.getByLabel('Confronta con', { exact: true }).selectOption(`card:${assets[1].id}`);
  assert((await benchmarkSaved).ok(), 'Benchmark non salvato');
  await page.waitForFunction(() => document.querySelector('.regression-panel .fold-aside')?.textContent.startsWith('contro '));
  await panel.getByLabel('Al', { exact: true }).fill('2026-06-30');
  async function calculate(expected = 200) {
    const pending = page.waitForResponse(response => response.url().endsWith(`/portfolios/${portfolio.id}/regression`));
    await panel.getByRole('button', { name: 'Calcola', exact: true }).click();
    const response = await pending;
    assert.equal(response.status(), expected, await response.text());
    return response.json();
  }
  // Si parte dai rendimenti settimanali: bastano 52 settimane.
  const result = await calculate();
  assert.equal(result.configuration.frequency, 'weekly');
  assert(result.fit.observations >= 52);
  assert(result.rolling.some(point => point.fit));
  await panel.locator('.reg-says').getByText(/^Per ogni/).waitFor();
  await panel.getByRole('region', { name: 'Beta nel tempo' }).locator('svg').first().waitFor();
  await panel.locator('.reg-fold summary').click();
  const download = page.waitForEvent('download');
  await panel.getByRole('button', { name: 'Esporta JSON', exact: true }).click();
  const saved = await download;
  assert(saved.suggestedFilename().endsWith('.json'));
  await saved.saveAs(join(out, 'regression-export.json'));

  for (const theme of themes(['light', 'dark'])) {
    await page.evaluate(value => { document.documentElement.dataset.theme = value; }, theme);
    for (const width of widths([1440, 375, 320])) {
      await page.setViewportSize({ width, height: 950 });
      await panel.scrollIntoViewIfNeeded();
      const dimensions = await page.evaluate(() => ({ width: innerWidth, scroll: document.documentElement.scrollWidth }));
      assert(dimensions.scroll <= dimensions.width, `Regressione ${theme} ${width}: overflow pagina`);
      const table = await panel.locator('.table-scroll').evaluate(element => ({ width: element.clientWidth, scroll: element.scrollWidth }));
      assert(table.scroll <= table.width + 1, `Coefficienti ${theme} ${width}: lettura orizzontale tagliata`);
      await panel.screenshot({ path: join(out, `regression-${theme}-${width}.png`) });
    }
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.evaluate(() => { document.documentElement.dataset.theme = 'light'; });
  // Un controllo cambiato lascia il risultato spento, non esportabile, finché non si ricalcola.
  await panel.getByRole('group', { name: 'Rendimenti' }).getByRole('button', { name: 'Mensili', exact: true }).click();
  await panel.locator('.reg-result.is-stale').waitFor();
  assert(await panel.getByRole('button', { name: 'Esporta JSON', exact: true }).isDisabled(), 'Risultato superato ancora esportabile');
  const monthly = await calculate();
  assert.equal(monthly.configuration.rolling_window, 36);
  await panel.locator('.reg-result:not(.is-stale)').waitFor();
  await panel.getByLabel('Dal', { exact: true }).fill('2026-01-01');
  await calculate(400);
  await panel.getByRole('alert').filter({ hasText: 'Servono almeno' }).waitFor();
  assert(await panel.getByRole('button', { name: 'Esporta JSON', exact: true }).isDisabled());
  // "Apri nell'analisi fattoriale" riparte da questo portafoglio e da questo benchmark.
  await panel.getByRole('link', { name: "Apri nell'analisi fattoriale" }).click();
  await page.waitForURL(url => url.pathname === '/analysis/factor-models' && url.searchParams.get('portfolio') === portfolio.id && url.searchParams.get('benchmark') === assets[1].id);
  await page.locator('.fa-page:not([data-loading])').waitFor();
  console.log('Regressioni E2E OK: dati reali congelati, settimanali e mensili, rolling, export, risultato superato spento, storia corta, rimando all\'analisi fattoriale e layout.');
}
