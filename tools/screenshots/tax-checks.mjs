import assert from 'node:assert/strict';
import { join } from 'node:path';
import { writeFileSync } from 'node:fs';
import { themes, widths, chooseTheme } from './coverage.mjs';

/** Il nuovo zainetto si crea dallo stato vuoto o dal menu del titolo. */
async function newWallet(page) {
  const empty = page.getByRole('heading', { name: 'Nessuno zainetto fiscale', exact: true });
  const picker = page.getByRole('button', { name: /^Zainetto fiscale: / });
  await empty.or(picker).first().waitFor();
  if (await empty.isVisible()) {
    await page.getByRole('button', { name: 'Nuovo zainetto', exact: true }).click();
  } else {
    await picker.click();
    await page.getByRole('menuitem', { name: /Nuovo zainetto/ }).click();
  }
  return page.locator('dialog.side-panel');
}

export async function checkTax({ page, context, api, base, out }) {
  const cards = (await api('GET', '/cards')).results;
  const card = cards.find(c => c.instrument_type === 'stock' && c.currency === 'EUR') ?? cards.find(c => c.instrument_type === 'etf' && c.currency === 'EUR');
  assert(card, 'Fixture con azione o ETF EUR necessaria');
  const account = await api('POST', '/accounts', { name: 'Conto fiscale E2E', opening_balance: 10000 });
  const portfolio = await api('POST', '/portfolios', { name: 'Portafoglio fiscale E2E', kind: 'real', account_id: account.id });
  const buy = await api('POST', `/portfolios/${portfolio.id}/transactions`, { card_id: card.id, type: 'buy', trade_date: '2025-01-02', quantity: 20, price: 100 });
  let walletId;
  const measurements = [];
  async function capture(name) {
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const dimensions = await page.evaluate(() => ({ width: innerWidth, scroll: document.documentElement.scrollWidth }));
    assert(dimensions.scroll <= dimensions.width, `${name}: overflow della pagina`);
    measurements.push({ name, ...dimensions });
    await page.screenshot({ path: join(out, `tax-${name}.png`), fullPage: true });
  }
  const tab = name => page.getByRole('navigation', { name: 'Viste della fiscalità' }).getByRole('button', { name: new RegExp(`^${name}`) }).click();
  const effect = page.getByRole('complementary', { name: 'Effetto delle vendite', exact: true });
  try {
    await page.goto(`${base}/tax?portfolio=${portfolio.id}`);
    const panel = await newWallet(page);
    await panel.getByLabel('Nome', { exact: true }).fill('Fineco E2E');
    // Il conto del portafoglio richiesto è già scelto: i portafogli seguono il conto.
    assert.match(await panel.locator('select').inputValue(), new RegExp(account.id));
    await panel.getByRole('button', { name: 'Crea zainetto', exact: true }).click();
    await page.getByRole('status').filter({ hasText: 'Zainetto «Fineco E2E» creato' }).waitFor();
    walletId = new URL(page.url()).searchParams.get('wallet');
    assert(walletId, 'Lo zainetto creato è nella URL');
    assert.deepEqual((await api('GET', `/tax-wallets/${walletId}`)).wallet.portfolio_ids, [portfolio.id]);

    // La prima lettura dalla banca, dal pannello laterale.
    await page.getByRole('button', { name: 'Nuova lettura', exact: true }).click();
    const reading = page.locator('dialog.side-panel');
    await reading.getByLabel('Data della lettura', { exact: true }).fill('2025-01-01');
    await reading.getByLabel('Anno di origine', { exact: true }).fill('2023');
    await reading.getByLabel('Minus (€)', { exact: true }).fill('600,00');
    await reading.getByRole('button', { name: 'Salva la lettura', exact: true }).click();
    await page.getByRole('status').filter({ hasText: 'Lettura salvata' }).waitFor();
    let workspace = await api('GET', `/tax-wallets/${walletId}`);
    assert.equal(workspace.state.balance, 600);
    // Explicit ETC-like profile for the fixture instrument, without changing its shared card.
    await api('PUT', `/tax-wallets/${walletId}`, { ...workspace.wallet, expected_revision: workspace.wallet.revision, profiles: { [card.id]: { kind: 'diverse', rate: 26, government_share: 0 } } });

    // Situazione: le minus della lettura, con la loro scadenza.
    await page.reload();
    await tab('Situazione');
    const losses = page.locator('.tax-losses');
    await losses.getByText('600,00 €', { exact: true }).first().waitFor();
    assert.match(await losses.innerText(), /Scadono il 31\/12\/2027/);

    // Simulatore: "Vendi" compila la vendita, l'effetto si ricalcola da solo.
    await tab('Simulatore');
    await page.getByRole('button', { name: `Vendi ${card.name}`, exact: true }).click();
    await page.getByLabel(`Quantità da vendere · ${card.name}`, { exact: true }).fill('10');
    let releaseCalculation;
    let calculationStarted;
    const heldCalculation = new Promise(resolve => { releaseCalculation = resolve; });
    const startedCalculation = new Promise(resolve => { calculationStarted = resolve; });
    // Si trattiene solo la prima richiesta: le successive passano.
    let held = false;
    const hold = async route => {
      if (held) return route.continue().catch(() => undefined);
      held = true;
      calculationStarted();
      await heldCalculation;
      await route.continue().catch(() => undefined);
    };
    await page.route('**/api/tax-wallets/*/simulate', hold);
    await page.getByLabel(`Prezzo · ${card.name}`, { exact: true }).fill('200');
    await startedCalculation;
    assert.equal(await effect.getAttribute('aria-busy'), 'true', 'Il ricalcolo è segnalato mentre è in corso');
    assert(await page.getByRole('button', { name: 'Salva scenario', exact: true }).isDisabled(), 'Non si salva un risultato vecchio');
    releaseCalculation();
    await page.waitForFunction(() => document.querySelector('[aria-label="Effetto delle vendite"]')?.textContent.includes('104,00'));
    await page.unroute('**/api/tax-wallets/*/simulate', hold);
    await page.getByRole('textbox', { name: 'Nome', exact: true }).fill('Vendita di prova');
    await page.getByRole('button', { name: 'Salva scenario', exact: true }).click();
    await page.getByRole('status').filter({ hasText: 'Scenario salvato.' }).waitFor();
    const [saved] = await api('GET', `/tax-wallets/${walletId}/scenarios`);
    assert.equal(saved.result.totals.tax, 104);

    // Lo scenario salvato si riapre già ricalcolato, con il confronto.
    await api('PATCH', `/portfolios/${portfolio.id}/transactions/${buy.id}`, { price: 110 });
    await page.reload();
    await tab('Simulatore');
    await page.locator('.tax-scenario-bar select').selectOption(saved.id);
    await page.waitForFunction(() => document.querySelector('[aria-label="Effetto delle vendite"]')?.textContent.includes('78,00'));
    const comparison = page.locator('.warn-strip').filter({ hasText: 'Ricalcolato con i dati di oggi' });
    assert.match(await comparison.innerText(), /imposte 104,00\s€.*Oggi: imposte 78,00\s€/s);
    assert.equal((await api('GET', `/tax-wallets/${walletId}/scenarios`))[0].result.totals.tax, 104, 'La fotografia salvata resta invariata');
    await page.getByRole('button', { name: 'Aggiorna scenario', exact: true }).click();
    await page.getByRole('status').filter({ hasText: 'Scenario aggiornato.' }).waitFor();
    assert.equal((await api('GET', `/tax-wallets/${walletId}/scenarios`))[0].result.totals.tax, 78);
    for (const theme of themes(['light', 'dark'])) {
      await page.setViewportSize({ width: 1440, height: 1000 });
      await chooseTheme(page, theme === 'light' ? 'Chiaro' : 'Scuro');
      for (const width of widths([1440, 375, 320])) {
        await page.setViewportSize({ width, height: 1000 });
        await capture(`simulation-${width}-${theme}`);
        await tab('Situazione');
        await capture(`situation-${width}-${theme}`);
        await tab('Zainetto');
        await capture(`wallet-${width}-${theme}`);
        await tab('Simulatore');
      }
    }
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.getByLabel(`Quantità da vendere · ${card.name}`, { exact: true }).fill('21');
    await effect.getByRole('alert').filter({ hasText: 'supera il posseduto' }).waitFor();
    assert(await page.getByRole('button', { name: 'Aggiorna scenario', exact: true }).isDisabled());
    await capture('quantity-error');

    // Una modifica concorrente non cancella la bozza dello zainetto.
    await tab('Zainetto');
    await page.getByLabel('Nome dello zainetto', { exact: true }).fill('La mia bozza');
    workspace = await api('GET', `/tax-wallets/${walletId}`);
    await api('PUT', `/tax-wallets/${walletId}`, { ...workspace.wallet, expected_revision: workspace.wallet.revision, name: 'Modifica concorrente' });
    const bar = page.getByRole('region', { name: 'Modifiche non salvate', exact: true });
    await bar.getByRole('button', { name: 'Salva zainetto', exact: true }).click();
    await page.getByRole('alert').filter({ hasText: /cambiati|cambiata/ }).first().waitFor();
    assert.equal(await page.getByLabel('Nome dello zainetto', { exact: true }).inputValue(), 'La mia bozza');
    await capture('conflict');
    await bar.getByRole('button', { name: 'Scarta', exact: true }).click();
    await page.getByRole('alertdialog').getByRole('button', { name: 'Conferma', exact: true }).click();
    await page.waitForFunction(() => [...document.querySelectorAll('input')].some(e => e.value === 'Modifica concorrente'));
    const state = await api('GET', `/tax-wallets/${walletId}`);
    assert.equal(state.state.balance, 600, 'La simulazione non consuma il saldo effettivo');
    assert.equal(state.positions[0].quantity, 20, 'La simulazione non vende titoli');
    writeFileSync(join(out, 'tax-measurements.json'), JSON.stringify(measurements, null, 2));
  } catch (error) {
    await page.screenshot({ path: join(out, 'tax-failure.png'), fullPage: true });
    console.log('Tax failure page:', (await page.locator('body').innerText()).slice(0, 5000));
    throw error;
  } finally {
    if (walletId) {
      const current = await api('GET', `/tax-wallets/${walletId}`);
      await api('DELETE', `/tax-wallets/${walletId}?expected_revision=${current.wallet.revision}`);
    }
    await api('DELETE', `/portfolios/${portfolio.id}`);
    await api('DELETE', `/accounts/${account.id}`);
  }
}
