import assert from 'node:assert/strict';
import { join } from 'node:path';
import { widths, rowAction } from './coverage.mjs';

export async function checkFiscalDisplay({ page, api, base, out }) {
  const cards = (await api('GET', '/cards')).results;
  const fund = cards.find(c => c.instrument_type === 'etf' && c.currency === 'EUR');
  // The offline fixture contains two ETFs; give one a temporary diverse-income
  // profile to reproduce the UniCredit calculation without downloading a card.
  const stock = cards.find(c => c.instrument_type === 'etf' && c.currency === 'EUR' && c.id !== fund?.id);
  assert(stock && fund, 'Fixture con due strumenti EUR');
  const originals = await Promise.all([stock, fund].map(c => api('GET', `/cards/${c.id}/tax-profile`)));
  const account = await api('POST', '/accounts', { name: 'Fiscalità leggibile', opening_balance: 100000 });
  const portfolio = await api('POST', '/portfolios', { name: 'Verifica imposte e commissioni ETF', kind: 'real', account_id: account.id });
  const path = `/portfolios/${portfolio.id}/transactions`;
  try {
    for (const [i, c] of [stock, fund].entries()) {
      await api('PUT', `/cards/${c.id}/tax-profile`, { expected_revision: originals[i].revision, kind: i ? 'fund' : 'diverse', mode: 'fixed', income_kind: 'capital', periods: [{ start: '1900-01-01', rate: i ? 12.5 : 26 }] });
    }
    await api('POST', path, { card_id: stock.id, type: 'buy', trade_date: '2025-02-24', quantity: 41, price: 47.91512, fees: 2.95 });
    const sale = await api('POST', path, { card_id: stock.id, type: 'sell', trade_date: '2025-03-27', quantity: 41, price: 54.6, fees: 2.95 });
    await api('POST', path, { card_id: fund.id, type: 'buy', trade_date: '2025-06-01', quantity: 20, price: 100 });
    const etf = await api('POST', path, { card_id: fund.id, type: 'sell', trade_date: '2025-08-25', quantity: 10, price: 112.032, fees: 6.95 });
    await api('POST', path, { card_id: fund.id, type: 'sell', trade_date: '2025-08-26', quantity: 10, price: 103.256, fees: 6.95 });
    const wallet = await api('POST', '/tax-wallets', { name: 'Sintesi fiscale', portfolio_ids: [portfolio.id], confirmed_zero: true });
    const activation = { account_id: account.id, from_origin: true, confirmed_zero: true };
    const preview = await api('POST', `/tax-wallets/${wallet.id}/activation-preview`, activation);
    await api('POST', `/tax-wallets/${wallet.id}/activate`, { ...activation, source_fingerprint: preview.source_fingerprint });
    await page.goto(`${base}/portfolios/real/${portfolio.id}?tab=transactions`);
    const cell = id => page.locator(`tr[data-transaction-id="${id}"] .transaction-fiscal`);
    await cell(etf.id).waitFor();
    assert.match(await cell(sale.id).innerText(), /Imposta 69,73/);
    assert(!/Minus/.test(await cell(sale.id).innerText()), 'Zero minus nascosti');
    assert.match(await cell(etf.id).innerText(), /Imposta 15,04/);
    // A fund taxed at 12.5% is all government bonds: its fees count at 48.08%.
    assert.match(await cell(etf.id).innerText(), /Minus da commissioni 3,34/);
    assert.match(await cell(etf.id).innerText(), /Addebito contabilizzato/);
    assert(!/0,00/.test(await cell(etf.id).innerText()), 'Nessuno zero tecnico nella sintesi');
    const register = page.getByRole('region', { name: 'Registro operazioni', exact: true });
    async function alignFiscalRow() {
      await cell(etf.id).scrollIntoViewIfNeeded();
      await cell(etf.id).evaluate(el => {
        const scroll = el.closest('[role="region"]');
        const header = scroll.querySelector('thead').getBoundingClientRect().height;
        scroll.scrollTop += el.getBoundingClientRect().top - scroll.getBoundingClientRect().top - header - 12;
      });
    }
    for (const width of widths([1440, 375, 320])) {
      await page.setViewportSize({ width, height: 1000 });
      await alignFiscalRow();
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `Overflow fiscal summary ${width}`);
      await register.screenshot({ path: join(out, `fiscal-summary-${width}.png`) });
      await cell(etf.id).getByText('Dettaglio fiscale', { exact: true }).click();
      assert.match(await cell(etf.id).innerText(), /anche in caso di guadagno/);
      await alignFiscalRow();
      await register.screenshot({ path: join(out, `fiscal-detail-${width}.png`) });
      await cell(etf.id).getByText('Dettaglio fiscale', { exact: true }).click();
    }
    await page.setViewportSize({ width: 1440, height: 1000 });
    await rowAction(page.locator(`tr[data-transaction-id="${sale.id}"]`), 'Modifica');
    const form = page.locator('.transaction-form');
    const advanced = form.locator('.withholding-fields');
    assert.equal(await advanced.evaluate(el => el.open), false);
    await advanced.locator('summary').click();
    await form.getByLabel('Gestione imposta', { exact: true }).selectOption('manual');
    assert.match(await advanced.locator('summary').innerText(), /manuale: 0,00/);
    const changed = page.waitForResponse(r => r.url().endsWith(`${path}/${sale.id}`) && r.request().method() === 'PATCH');
    await form.getByRole('button', { name: 'Salva modifiche', exact: true }).click();
    assert((await changed).ok());
    await cell(sale.id).getByText('Inclusa nell’operazione', { exact: true }).waitFor();
    assert.equal(await cell(sale.id).locator(':scope > .compact-meta').first().innerText(), 'Inclusa nell’operazione');
    assert(!/Imposta da verificare/.test(await cell(sale.id).innerText()), 'Un addebito sostituito non resta sospeso');
    const balance = (await api('GET', `/accounts/${account.id}`)).balance;
    const stored = (await api('GET', path)).results.find(t => t.id === sale.id);
    assert.equal(stored.tax_source, 'manual');
    assert.equal(stored.tax, 0);
    await rowAction(page.locator(`tr[data-transaction-id="${sale.id}"]`), 'Modifica');
    await form.locator('.withholding-fields > summary').click();
    await form.getByLabel('Imposta già trattenuta sulla vendita', { exact: true }).fill('invalid');
    await form.locator('.withholding-fields > summary').click();
    await form.getByRole('button', { name: 'Salva modifiche', exact: true }).click();
    // I dettagli si aprono al fotogramma successivo (focusEntry): si aspetta, non si legge subito.
    await form.locator('.withholding-fields[open]').waitFor({ timeout: 5000 }).catch(() => assert.fail('Errore apre i dettagli'));
    await form.getByRole('button', { name: 'Annulla modifica', exact: true }).click();
    assert.equal((await api('GET', `/accounts/${account.id}`)).balance, balance);
    console.log('E2E sintesi fiscale OK: UniCredit, ETF, minus da commissioni, ritenuta zero, dettagli e layout.');
  } finally {
    await api('DELETE', `/portfolios/${portfolio.id}`);
    await api('DELETE', `/accounts/${account.id}`);
    for (const [i, c] of [stock, fund].entries()) {
      const current = await api('GET', `/cards/${c.id}/tax-profile`);
      await api('PUT', `/cards/${c.id}/tax-profile`, { ...originals[i], expected_revision: current.revision });
    }
  }
}
