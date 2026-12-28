import assert from 'node:assert/strict';
import { join } from 'node:path';
import { themes, widths, rowAction } from './coverage.mjs';

export async function checkLedgers({ page, context, api, base, out }) {
  const card = (await api('GET', '/cards')).results.find(c => c.instrument_type === 'etf' && c.currency === 'EUR');
  assert(card, 'Fixture senza ETF in EUR');
  const account = await api('POST', '/accounts', { name: 'Registro E2E', opening_balance: 20000 });
  const portfolio = await api('POST', '/portfolios', { name: 'Registro E2E', kind: 'real', account_id: account.id });
  const path = `/portfolios/${portfolio.id}/transactions`;
  const url = `${base}/portfolios/real/${portfolio.id}`;
  const txs = [];
  for (const [i, note] of ['Alfa società 100%_bonus', 'Beta', 'Alfa'].entries()) {
    txs.push(await api('POST', path, { card_id: card.id, type: 'buy', trade_date: `2026-01-0${i+5}`, quantity: 1, price: 100, note }));
  }
  for (let i = 0; i < 103; i++) await api('POST', `/accounts/${account.id}/movements`, {
    movement_date: '2026-02-01', amount: 1, category: 'altre entrate', description: `Ricerca società 100%_ · ${i}`
  });
  const panel = () => page.locator('section.ledger-card');
  const filters = () => page.getByRole('form', { name: 'Filtri registro operazioni' });
  const rows = () => panel().locator('tbody tr[data-transaction-id]');
  const region = () => panel().getByRole('region', { name: 'Registro operazioni', exact: true });
  const handle = () => panel().getByRole('separator');
  async function openTransactions() {
    await page.getByRole('button', { name: 'Operazioni', exact: true }).click();
    await panel().waitFor();
    await page.waitForFunction(() => document.querySelector('[aria-label="Filtri registro operazioni"] button[type="submit"]')?.disabled === false);
  }
  async function search(query) {
    await filters().getByLabel('Cerca operazioni', { exact: true }).fill(query);
    const response = page.waitForResponse(r => r.url().includes(`${path}?`) && r.request().method() === 'GET');
    await filters().getByRole('button', { name: 'Filtra', exact: true }).click();
    assert((await response).ok());
    await page.waitForFunction(() => !document.querySelector('[aria-label="Registro operazioni"] button:disabled'));
  }
  async function size() { return Math.round(await region().evaluate(el => el.getBoundingClientRect().height)); }
  async function expectSize(height) {
    await page.waitForFunction(expected => Math.round(document.querySelector('[aria-label="Registro operazioni"][role="region"]').getBoundingClientRect().height) === expected, height);
  }
  async function capture(name) {
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${name}: overflow orizzontale`);
    await page.screenshot({ path: join(out, `ledger-${name}.png`), fullPage: true });
    const content = name.startsWith('transactions-') ? panel() : page.locator('section.movements-card');
    await content.screenshot({ path: join(out, `ledger-panel-${name}.png`) });
  }
  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto(url); await openTransactions();
    assert.equal(await rows().count(), 3);
    await search(' SOCIETÀ 100%_ ');
    assert.equal(await rows().count(), 1);
    const filteredLink = panel().getByRole('link', { name: 'Esporta i filtrati', exact: true });
    const csv = await context.request.get(new URL(await filteredLink.getAttribute('href'), base).href);
    assert.equal((await csv.text()).trim().split('\n').length, 2);
    await filters().getByLabel('Cerca operazioni').fill('bozza non applicata');
    assert.equal(new URL(await filteredLink.getAttribute('href'), base).searchParams.get('query'), 'SOCIETÀ 100%_');
    await rowAction(rows(), 'Modifica');
    assert.equal(await page.locator('input[name="trade_date"]').inputValue(), '2026-01-05');
    await page.getByRole('button', { name: 'Annulla modifica', exact: true }).click();
    await rowAction(rows(), 'Ripeti operazione');
    await page.locator('.transaction-duplicate').waitFor();
    // Il modulo sta in un pannello: chiuderlo conserva la bozza, che il filtro non tocca.
    await page.getByRole('button', { name: 'Chiudi il modulo (la bozza resta)', exact: true }).click();
    await search('missing');
    assert.equal(await rows().count(), 0);
    await page.getByRole('button', { name: 'Nuova operazione', exact: true }).click();
    assert(await page.locator('.transaction-duplicate').isVisible(), 'Il filtro ha nascosto il duplicato al modulo');
    await page.getByRole('button', { name: 'Annulla ripetizione', exact: true }).click();
    await filters().getByRole('button', { name: 'Azzera filtri' }).click();
    assert.equal(await rows().count(), 3);
    await filters().getByLabel('Dal', { exact: true }).fill('2026-02-01');
    await filters().getByLabel('Al', { exact: true }).fill('2026-01-01');
    await filters().getByRole('button', { name: 'Filtra', exact: true }).click();
    await panel().getByRole('alert').waitFor(); assert.equal(await rows().count(), 3);
    await filters().getByRole('button', { name: 'Azzera filtri' }).click();
    // A response arriving after reset must not restore the old filter.
    let release, started;
    const ready = new Promise(resolve => { started = resolve; });
    const gate = new Promise(resolve => { release = resolve; });
    const pattern = `**/api${path}?*`;
    await page.route(pattern, async route => { const result = await route.fetch(); started(); await gate; await route.fulfill({ response: result }); });
    await filters().getByLabel('Cerca operazioni').fill('Beta');
    await filters().getByRole('button', { name: 'Filtra', exact: true }).click();
    await ready;
    await filters().getByRole('button', { name: 'Azzera filtri' }).click();
    const response = page.waitForResponse(r => r.url().includes(`${path}?`));
    release(); await response; await page.unroute(pattern);
    assert.equal(await rows().count(), 3);
    // Pointer and keyboard resize; preferences survive collapse and reload.
    const oldHeight = await size();
    await handle().scrollIntoViewIfNeeded();
    const bounds = await handle().boundingBox();
    await page.mouse.move(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2);
    await page.mouse.down(); await page.mouse.move(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2 + 120, { steps: 8 }); await page.mouse.up();
    assert((await size()) > oldHeight + 90);
    await handle().focus(); await page.keyboard.press('End');
    await expectSize(850);
    await page.reload(); await openTransactions(); await expectSize(850);
    await page.setViewportSize({ width: 1440, height: 600 }); await expectSize(510);
    await page.setViewportSize({ width: 1440, height: 1000 }); await expectSize(850);
    await page.emulateMedia({ media: 'print' });
    assert.equal(await region().evaluate(el => getComputedStyle(el).maxHeight), 'none');
    await page.emulateMedia({ media: 'screen' });
    for (const width of widths([1440, 480, 375, 320])) {
      await page.setViewportSize({ width, height: 1000 });
      assert.equal(await handle().isVisible(), width > 640);
      if (width <= 640) assert((await size()) <= 460);
      for (const theme of themes(['light', 'dark'])) {
        await page.emulateMedia({ colorScheme: theme }); await capture(`transactions-${width}-${theme}`);
      }
    }
    await page.setViewportSize({ width: 1440, height: 1000 });
    await expectSize(850);
    await panel().getByRole('button', { name: 'Ripristina altezza · Registro operazioni', exact: true }).click();
    assert((await size()) <= 460);
    await page.reload(); await openTransactions(); assert((await size()) <= 460);
    // L'isolamento delle preferenze fra utenti è un test unitario
    // (frontend/src/__tests__/panels.test.ts): nessuna pagina comune a due
    // utenti ha più un riquadro ridimensionabile.
    // Movement search is applied before paging; "Mostra altri" appends the next page.
    await page.goto(`${base}/accounts/${account.id}`);
    const movementPanel = page.locator('section.movements-card');
    const movementForm = page.getByRole('form', { name: 'Filtri movimenti' });
    await movementForm.getByLabel('Cerca', { exact: true }).fill(' società 100%_ ');
    await movementPanel.getByRole('status').filter({ hasText: '100 di 103 movimenti' }).waitFor();
    assert.equal(await movementPanel.locator('tbody tr').count(), 100);
    await movementPanel.getByRole('button', { name: 'Mostra altri 3', exact: true }).click();
    await movementPanel.getByRole('status').filter({ hasText: '103 di 103 movimenti' }).waitFor();
    assert.equal(await movementPanel.locator('tbody tr').count(), 103);
    const movementCsv = await context.request.get(new URL(await movementForm.getByRole('link', { name: 'Esporta' }).getAttribute('href'), base).href);
    assert.equal((await movementCsv.text()).trim().split('\n').length, 104);
    await movementForm.getByLabel('Origine').selectOption('transaction');
    await movementPanel.getByRole('status').filter({ hasText: '0 di 0 movimenti' }).waitFor();
    await movementForm.getByLabel('Origine').selectOption('');
    for (const width of widths([1440, 480, 375, 320])) {
      await page.setViewportSize({ width, height: 1000 });
      for (const theme of themes(['light', 'dark'])) {
        await page.emulateMedia({ colorScheme: theme }); await capture(`movements-${width}-${theme}`);
      }
    }
    await movementForm.getByRole('button', { name: 'Azzera filtri' }).click();
    await movementPanel.getByRole('status').filter({ hasText: '100 di 106 movimenti' }).waitFor();
    assert.equal(await movementPanel.locator('tbody tr').count(), 100);
    assert.equal(await movementForm.getByLabel('Cerca', { exact: true }).inputValue(), '');
    // Un saldo negativo verificato si nasconde finché resta lo stesso primo rosso.
    await api('POST', `/accounts/${account.id}/movements`, { movement_date: '2026-03-01', amount: -30000, category: 'altre spese', description: 'Rosso E2E' });
    await page.reload();
    const negative = () => movementPanel.locator('.warn-strip-loss').filter({ hasText: 'Saldo negativo.' });
    await negative().waitFor();
    await negative().getByRole('button', { name: 'È corretto, non mostrarlo più', exact: true }).click();
    await negative().waitFor({ state: 'detached' });
    await page.reload(); await movementPanel.getByRole('status').filter({ hasText: 'movimenti' }).waitFor();
    assert.equal(await negative().count(), 0);
    await api('POST', `/accounts/${account.id}/movements`, { movement_date: '2026-02-15', amount: -25000, category: 'altre spese', description: 'Rosso E2E prima' });
    await page.reload();
    await negative().filter({ hasText: /15\/0?2\/2026/ }).waitFor();
    // Prossimi addebiti: senza bollo e senza zainetto automatico il riquadro non c'è;
    // con il bollo trimestrale compare la stima e il confronto con il saldo.
    const upcoming = () => page.locator('section.upcoming-charges');
    assert.equal(await upcoming().count(), 0);
    await page.goto(`${base}/accounts/${account.id}?tab=settings`);
    const stampCard = page.locator('.account-settings section').filter({ has: page.getByRole('heading', { name: 'Bollo', exact: true }) });
    await stampCard.getByLabel('Addebito del bollo').selectOption('quarterly');
    await stampCard.getByLabel('Quota fissa annua del conto (€)').fill('34.2');
    await page.getByRole('button', { name: 'Salva impostazioni', exact: true }).click();
    await page.locator('.status-banner').filter({ hasText: 'Impostazioni del conto salvate.' }).waitFor();
    assert.equal((await api('GET', `/accounts/${account.id}`)).stamp_duty_period, 'quarterly');
    await page.goto(`${base}/accounts/${account.id}`);
    await upcoming().getByText('Bollo del trimestre in corso').waitFor();
    await upcoming().locator('.pill').filter({ hasText: /mancano|coperti/ }).waitFor();
    await upcoming().getByRole('link', { name: 'simulatore della Fiscalità' }).waitFor();
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto(url); await openTransactions();
    await search('Beta');
    await rowAction(rows(), 'Elimina');
    await page.getByRole('alertdialog').getByRole('button', { name: 'Elimina', exact: true }).click();
    await panel().getByText('Nessuna operazione corrisponde ai filtri.', { exact: true }).waitFor();
    assert.equal((await api('GET', path)).total, 2);
    await filters().getByRole('button', { name: 'Azzera filtri' }).click();
    assert.equal(await rows().count(), 2);
    // Corrupt preferences and storage failures must leave the controls usable.
    const heightKey = await page.evaluate(() => Object.keys(localStorage).find(key => key.startsWith('panel-height:') && key.endsWith(':transaction-history-1')));
    // A pointer preference was reset earlier, so create one for this route first.
    await handle().focus(); await page.keyboard.press('End'); await expectSize(850);
    const savedKey = heightKey ?? await page.evaluate(() => Object.keys(localStorage).find(key => key.startsWith('panel-height:') && key.endsWith(':transaction-history-1')));
    assert(savedKey);
    await page.evaluate(key => localStorage.setItem(key, 'NaN'), savedKey);
    await page.reload(); await openTransactions(); assert((await size()) <= 460);
    await page.evaluate(() => {
      const original = Storage.prototype.setItem;
      Storage.prototype.setItem = function(key, value) {
        if (key.startsWith('panel-height:')) throw new DOMException('storage disabled', 'SecurityError');
        return original.call(this, key, value);
      };
    });
    await handle().focus(); await page.keyboard.press('End'); await expectSize(850);
    await page.reload(); await openTransactions(); assert((await size()) <= 460);

  } finally {
    await page.unrouteAll({ behavior: 'wait' });
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.emulateMedia({ colorScheme: 'light', media: 'screen' });
    await api('DELETE', `/portfolios/${portfolio.id}`);
    await api('DELETE', `/accounts/${account.id}`);
  }
  console.log('E2E registri: filtri, export multipagina, duplicati, risposte obsolete, ridimensionamento, memoria e screenshot a quattro larghezze.');
}
