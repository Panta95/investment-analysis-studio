import assert from 'node:assert/strict';
import { join } from 'node:path';
import { themes, widths } from './coverage.mjs';

export async function checkWealthModes({ page, context, api, base, out }) {
  const card = (await api('GET', '/cards')).results.find(c => c.instrument_type === 'etf' && c.currency === 'EUR');
  assert(card, 'Fixture senza ETF in EUR');
  const account = await api('POST', '/accounts', { name: 'Vista investimenti', opening_balance: 0 });
  const portfolio = await api('POST', '/portfolios', { name: 'Investimenti senza versamenti', kind: 'real', account_id: account.id });
  await api('POST', `/portfolios/${portfolio.id}/transactions`, {
    card_id: card.id, type: 'buy', trade_date: '2026-01-05', quantity: 10, price: 100,
  });
  const group = await api('POST', '/portfolio-groups', { name: 'Gruppo vista investimenti', portfolio_ids: [portfolio.id] });
  const view = page.locator('.wealth-view');
  const mode = page.getByRole('group', { name: 'Vista della panoramica' });
  const invested = view.getByText('Capitale investito netto', { exact: true });
  // La liquidità nella fascia sotto il valore (Patrimonio) o nella card del
  // valore (gruppo, conto): c'è solo con i conti.
  const cash = view.locator('.measure-strip dt').filter({ hasText: /^(Liquidità|Liquidità dei conti)$/ });
  const valueChart = view.locator('.svg-chart').first();
  const fullLabel = /^(Patrimonio completo|Con la liquidità)$/;
  async function settled() {
    await view.locator('.wealth-hero-value').waitFor();
    await valueChart.waitFor();
  }
  async function switchMode(full) {
    await mode.getByRole('button', { name: full ? fullLabel : 'Solo investimenti', exact: !full }).click();
    await cash.first().waitFor({ state: full ? 'visible' : 'detached' });
    await settled();
    assert.equal(await cash.count(), full ? 1 : 0);
    assert.equal(await invested.count(), full ? 0 : 1);
    assert.equal(await valueChart.locator('.legend-item').count(), full ? 1 : 2);
    assert.equal(await view.getByText('Guadagno (dividendi inclusi)', { exact: true }).count(), full ? 0 : 1);
    const summaryValue = view.locator('.wealth-hero-value');
    const historyValue = view.locator('.history-stats > div').filter({ hasText: /^Valore al / }).locator('dd.figure');
    assert.equal(await summaryValue.innerText(), await historyValue.innerText(), 'Totale superiore diverso dall’ultimo punto del grafico');
    if (!full) {
      const summaryGain = view.locator('.ledger-total .figure');
      const historyGain = view.locator('.history-stats > div').filter({ hasText: /^Guadagno \(dividendi inclusi\)/ }).locator('dd.figure');
      assert.equal(await summaryGain.innerText(), await historyGain.innerText(), 'Guadagno non riconciliato');
    }
  }

  await page.evaluate(() => {
    for (const key of Object.keys(localStorage)) if (key.startsWith('wealth-mode:')) localStorage.removeItem(key);
  });
  await page.goto(`${base}/wealth`);
  await settled();
  assert.equal(await mode.getByRole('button', { name: 'Solo investimenti', exact: true }).getAttribute('aria-pressed'), 'true');
  await switchMode(true);
  await page.reload();
  await settled();
  assert.equal(await cash.count(), 1, 'Preferenza persa dopo F5');

  for (const route of [`groups/${group.id}`, `accounts/${account.id}?tab=broker`]) {
    await page.goto(`${base}/${route}`);
    await settled();
    assert.equal(await cash.count(), 1, 'Preferenza non condivisa tra panoramiche');
    await switchMode(false);
    await switchMode(true);
  }

  // Cambiare prospettiva non deve cancellare una bozza del movimento del conto.
  {
    const movementForm = page.locator('dialog.side-panel form');
    await page.getByRole('button', { name: 'Nuovo movimento', exact: true }).click();
    await movementForm.getByLabel('Descrizione', { exact: true }).fill('Bozza conservata');
    await page.keyboard.press('Escape');
    await switchMode(false);
    await page.getByRole('button', { name: 'Nuovo movimento', exact: true }).click();
    assert.equal(await movementForm.getByLabel('Descrizione', { exact: true }).inputValue(), 'Bozza conservata');
    await movementForm.getByRole('button', { name: 'Annulla compilazione', exact: true }).click();
  }

  await page.goto(`${base}/groups/${group.id}`);
  await settled();
  await switchMode(false);
  await page.getByRole('group', { name: 'Periodo', exact: true }).getByRole('button', { name: '3A', exact: true }).click();
  await settled();
  const select = view.getByRole('combobox');
  await select.locator('option').nth(1).waitFor({ state: 'attached' });
  const options = await select.locator('option').evaluateAll(items => items.map(item => item.value).filter(Boolean));
  assert(options.length, 'Benchmark assenti');
  await select.selectOption(options[0]);
  await settled();
  await switchMode(true);
  assert.equal(await select.inputValue(), options[0]);
  assert.equal(await page.getByRole('group', { name: 'Periodo', exact: true }).getByRole('button', { name: '3A', exact: true }).getAttribute('aria-pressed'), 'true');
  await select.selectOption('');
  await settled();

  // A completed price refresh must reload both summary and history, retaining the period.
  await page.route('**/api/refresh', route => route.fulfill({ contentType: 'application/x-ndjson', body: JSON.stringify({ event: 'done', results: [], summary: { total: 0, updated: 0, unchanged: 0, skipped: 0, errors: 0 } }) + '\n' }));
  const summaryReload = page.waitForResponse(r => r.url().includes(`/portfolio-groups/${group.id}/overview?`));
  const historyReload = page.waitForResponse(r => r.url().includes(`/portfolio-groups/${group.id}/history?`));
  await view.getByRole('button', { name: 'Aggiorna prezzi', exact: true }).click();
  assert((await summaryReload).ok()); assert((await historyReload).ok());
  await settled();
  assert.equal(await page.getByRole('group', { name: 'Periodo', exact: true }).getByRole('button', { name: '3A', exact: true }).getAttribute('aria-pressed'), 'true');
  await page.unroute('**/api/refresh');

  // Una risposta della vista precedente arriva dopo il ritorno a investimenti.
  await switchMode(false);
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  let arrivals = 0;
  let bothArrived;
  const started = new Promise(resolve => { bothArrived = resolve; });
  const pending = [];
  await page.route('**/api/portfolio-groups/*/*?**', async route => {
    const url = new URL(route.request().url());
    if (url.searchParams.get('include_accounts') !== 'true') return route.continue();
    const response = await route.fetch();
    arrivals++;
    if (arrivals === 2) bothArrived();
    const done = (async () => { await gate; await route.fulfill({ response }); })();
    pending.push(done);
    await done;
  });
  await mode.getByRole('button', { name: fullLabel }).click();
  await started;
  assert.equal(await cash.count(), 0, 'Riepilogo precedente mostrato durante il caricamento');
  assert.equal(await view.locator('.svg-chart').count(), 0, 'Grafico precedente mostrato sotto il nuovo titolo');
  await switchMode(false);
  release();
  await Promise.all(pending);
  await page.unroute('**/api/portfolio-groups/*/*?**');
  await page.waitForLoadState('networkidle');
  assert.equal(await cash.count(), 0);
  assert.equal(await valueChart.locator('.legend-item').count(), 2);

  await page.goto(`${base}/wealth`);
  await settled();
  for (const width of widths([1440, 480, 375, 320])) {
    await page.setViewportSize({ width, height: 1000 });
    for (const colorScheme of themes(['light', 'dark'])) {
      await page.emulateMedia({ colorScheme });
      for (const full of [false, true]) {
        await switchMode(full);
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Overflow vista patrimonio a ${width}`);
        await page.screenshot({ path: join(out, `wealth-mode-${full ? 'complete' : 'investments'}-${width}-${colorScheme}.png`), fullPage: true });
      }
    }
  }

  // Simula la preferenza di un altro utente: non deve influire su quello corrente.
  const user = (await api('GET', '/auth/session')).user;
  await page.evaluate(id => {
    localStorage.setItem('wealth-mode:another-user', 'wealth');
    localStorage.removeItem(`wealth-mode:${id}`);
  }, user.id);
  await page.reload();
  await settled();
  assert.equal(await cash.count(), 0, 'Preferenza di un altro utente applicata');
  const secondPage = await context.newPage();
  await secondPage.goto(`${base}/wealth`);
  await secondPage.locator('.wealth-view .svg-chart').first().waitFor();
  await secondPage.getByRole('group', { name: 'Vista della panoramica' }).getByRole('button', { name: 'Patrimonio completo', exact: true }).click();
  await cash.waitFor();
  await secondPage.close();
  await switchMode(false);
  assert.equal((await api('GET', `/accounts/${account.id}`)).balance, -1000, 'Il cambio vista ha alterato il saldo');
  const empty = await api('POST', '/accounts', { name: 'Intermediario senza investimenti', opening_balance: 500 });
  // Un conto senza portafogli non ha la scheda "Presso l'intermediario", nemmeno
  // chiedendola dall'indirizzo: si apre sui movimenti.
  await page.goto(`${base}/accounts/${empty.id}?tab=broker`);
  await page.locator('section.movements-card').waitFor();
  assert.equal(await page.getByRole('button', { name: "Presso l'intermediario", exact: true }).count(), 0);
  assert.equal(await view.count(), 0);
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.emulateMedia({ colorScheme: 'light' });
}
