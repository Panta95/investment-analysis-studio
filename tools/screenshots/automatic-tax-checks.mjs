import assert from 'node:assert/strict';
import { join } from 'node:path';
import { rowAction, widths } from './coverage.mjs';

export async function checkAutomaticTax({ page, api, base, out }) {
  const cards = (await api('GET', '/cards')).results;
  const card = cards.find(c => c.instrument_type === 'stock' && c.currency === 'EUR') ?? cards.find(c => c.instrument_type === 'etf' && c.currency === 'EUR');
  assert(card, 'Strumento EUR nella fixture');
  const originalProfile = await api('GET', `/cards/${card.id}/tax-profile`);
  await api('PUT', `/cards/${card.id}/tax-profile`, { expected_revision: originalProfile.revision, kind: 'diverse', mode: 'fixed', income_kind: 'capital', periods: [{ start: '1900-01-01', end: null, rate_mode: 'effective', rate: 26, government_share: 0 }] });
  const account = await api('POST', '/accounts', { name: 'Conto fiscalità automatica', opening_balance: 10000 });
  const p = await api('POST', '/portfolios', { name: 'Portafoglio fiscalità automatica', kind: 'real', account_id: account.id });
  const tx = `/portfolios/${p.id}/transactions`;
  await api('POST', tx, { card_id: card.id, type: 'buy', trade_date: '2025-01-02', quantity: 10, price: 100 });
  const sale = await api('POST', tx, { card_id: card.id, type: 'sell', trade_date: '2025-02-03', quantity: 10, price: 200 });
  const wallet = await api('POST', '/tax-wallets', { name: 'Fineco automatico', portfolio_ids: [p.id], snapshots: [{ as_of: '2024-12-31', buckets: [{ year: 2023, amount: 600 }] }] });
  const wp = `/tax-wallets/${wallet.id}`;
  try {
    await page.goto(`${base}/tax?wallet=${wallet.id}`);
    // Gli addebiti si attivano dalla striscia, nel pannello laterale con l'anteprima.
    await page.getByRole('button', { name: 'Attiva gli addebiti', exact: true }).click();
    const panel = page.locator('dialog.side-panel');
    const preview = panel.getByLabel('Anteprima attivazione', { exact: true });
    await preview.waitFor();
    await page.waitForFunction(() => document.querySelector('[aria-label="Anteprima attivazione"]')?.textContent.includes('104,00'));
    assert.equal((await api('GET', `/accounts/${account.id}`)).balance, 11000);
    await panel.getByRole('button', { name: 'Attiva gli addebiti', exact: true }).click();
    await page.getByRole('status').filter({ hasText: 'Addebiti automatici attivi' }).waitFor();
    assert.equal((await api('GET', `/accounts/${account.id}`)).balance, 10896);
    let ledger = (await api('GET', wp)).ledger;
    const settlement = ledger.settlements[0];
    await page.getByRole('navigation', { name: 'Viste della fiscalità' }).getByRole('button', { name: /^Imposte e addebiti/ }).click();
    const item = page.locator(`#settlement-${settlement.id}`);
    await rowAction(item, 'Correggi o verifica');
    await panel.getByLabel('Imposta addebitata (€)', { exact: true }).fill('100');
    await panel.getByRole('button', { name: 'Salva correzione', exact: true }).click();
    await item.getByText('importo o data corretti a mano').waitFor();
    assert.equal((await api('GET', `/accounts/${account.id}`)).balance, 10900);
    // "Segna verificata" non cambia importo e data corretti a mano.
    await item.getByRole('button', { name: 'Segna verificata', exact: true }).click();
    await item.getByText('Verificata', { exact: true }).waitFor();
    assert.equal((await api('GET', wp)).ledger.settlements[0].amount, 100);
    await api('PATCH', `${tx}/${sale.id}`, { price: 210 });
    ledger = (await api('GET', wp)).ledger;
    assert.equal(ledger.settlements[0].amount, 100);
    assert.equal(ledger.settlements[0].calculated_amount, 130);
    assert(ledger.settlements[0].verified);
    await page.goto(`${base}/tax?wallet=${wallet.id}&tab=register`);
    await page.getByRole('heading', { name: 'Registro fiscale', exact: true }).waitFor();
    const table = page.locator('table.tax-register-table');
    const euro = value => value.toLocaleString('it-IT', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const total = ledger.state.events.reduce((sum, e) => sum + e.operative_tax, 0);
    const footer = await table.locator('tfoot').textContent();
    const rows = ledger.state.events.length + ledger.state.expired.length;
    assert(footer.includes(`${rows} ${rows === 1 ? 'riga' : 'righe'}`) && footer.includes(euro(total)), `Totale imposte nel registro: ${footer}`);
    // L'imposta calcolata compare solo dove è diversa da quella addebitata.
    assert.match(await table.locator('tbody tr').first().innerText(), /calcolata 130,00/);
    const order = table.locator('th[aria-sort]');
    assert.equal(await order.getAttribute('aria-sort'), 'descending');
    await order.getByRole('button').click();
    assert.equal(await order.getAttribute('aria-sort'), 'ascending');
    // Il calcolo si apre sotto la riga.
    await table.locator('tbody tr.clickable-row').first().click();
    await table.locator('.detail-row').getByText('Imposta calcolata').waitFor();
    for (const width of widths([1440, 375, 320])) {
      await page.setViewportSize({ width, height: 1000 });
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `Overflow fiscal ledger ${width}`);
      await page.screenshot({ path: join(out, `automatic-tax-ledger-${width}.png`), fullPage: true });
    }
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto(`${base}/instruments/${card.id}?view=tax`);
    await page.getByLabel('Tassazione', { exact: true }).selectOption('variable');
    await page.getByLabel('Inizio periodo 1', { exact: true }).fill('2025-01-01');
    await page.getByLabel('Fine periodo 1', { exact: true }).fill('2025-06-30');
    await page.getByRole('button', { name: 'Aggiungi periodo', exact: true }).click();
    await page.getByLabel('Inizio periodo 2', { exact: true }).fill('2025-07-01');
    await page.getByLabel('Fine periodo 2', { exact: true }).fill('2025-12-31');
    await page.getByLabel('Aliquota effettiva (%)', { exact: true }).nth(1).fill('15');
    await page.getByRole('button', { name: 'Salva profilo fiscale', exact: true }).click();
    await page.getByRole('status').filter({ hasText: 'Profilo salvato.' }).waitFor();
    assert.equal((await api('GET', wp)).ledger.settlements[0].amount, 100);
    await page.screenshot({ path: join(out, 'automatic-tax-profile.png'), fullPage: true });
    await page.goto(`${base}/accounts/${account.id}`);
    // L'origine del movimento rimanda alla Fiscalità; correggere sta nel menu della riga.
    const taxRow = page.locator('section.movements-card tbody tr').filter({ has: page.locator('.origin a', { hasText: /^Imposta/ }) });
    await taxRow.waitFor();
    await page.screenshot({ path: join(out, 'automatic-tax-account.png'), fullPage: true });
    await rowAction(taxRow, 'Apri / correggi imposta');
    // Il movimento d'imposta apre la sua riga in Imposte e addebiti.
    await page.locator('tr.tax-highlight[id^="settlement-"]').waitFor();
  } catch (error) {
    await page.screenshot({ path: join(out, 'automatic-tax-failure.png'), fullPage: true });
    console.log((await page.locator('body').innerText()).slice(-7000));
    throw error;
  } finally {
    // Removing test transactions reconciles the derived payments. The empty fiscal
    // workspace remains in this disposable fixture, preserving its audit trail.
    await api('DELETE', `/portfolios/${p.id}`);
    await api('DELETE', `/accounts/${account.id}`);
    const currentProfile = await api('GET', `/cards/${card.id}/tax-profile`);
    await api('PUT', `/cards/${card.id}/tax-profile`, { ...originalProfile, expected_revision: currentProfile.revision });
  }
}
