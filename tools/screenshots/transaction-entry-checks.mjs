import assert from 'node:assert/strict';
import { join } from 'node:path';
import { openNewOperation, rowAction, themes, widths } from './coverage.mjs';

export async function checkTransactionEntry({ page, context, api, base, out, card }) {
  const account = await api('POST', '/accounts', { name: 'E2E inserimento manuale', opening_balance: 20000 });
  const portfolio = await api('POST', '/portfolios', { name: 'E2E operazioni rapide', kind: 'real', account_id: account.id });
  const path = `/portfolios/${portfolio.id}/transactions`;
  await page.goto(`${base}/portfolios/real/${portfolio.id}?tab=transactions`);
  await openNewOperation(page);
  const form = page.locator('.transaction-form');
  const firstRow = () => page.locator('tr[data-transaction-id]').first();
  const field = name => form.locator(`[name="${name}"]`);
  const save = name => form.getByRole('button', { name, exact: true });
  async function settled() {
    await page.waitForFunction(() => {
      // Registrata l'operazione, il pannello si chiude: niente da aspettare.
      const fields = document.querySelector('.transaction-fields');
      const reloading = document.querySelector('.ledger-count')?.textContent.startsWith('Caricamento');
      return !reloading && (!fields || !fields.disabled && !fields.querySelector('button[type="submit"]').disabled);
    });
  }
  async function submit(name = 'Registra operazione', method = 'POST', expected = 200) {
    const response = page.waitForResponse(r => r.url().includes(path) && r.request().method() === method);
    await save(name).click();
    const result = await response;
    assert.equal(result.status(), expected, await result.text());
    await settled();
    return result.json();
  }
  await settled();
  // Ticker e ISIN trovano la stessa scheda anche con un nome molto lungo.
  assert(card.canonical_symbol && card.isin, 'Fixture priva di ticker o ISIN');
  for (const query of [card.canonical_symbol.toLowerCase(), card.isin.toLowerCase()]) {
    await field('card_id').fill(query);
    const option = page.getByRole('option').filter({ hasText: card.name });
    await option.waitFor();
    assert.equal(await option.count(), 1);
    await field('card_id').press('Enter');
    assert.equal(await field('card_id').inputValue(), card.name);
  }
  // Invio senza risultati non deve registrare accidentalmente il modulo.
  await field('card_id').fill('nessuno-strumento-qui');
  await field('card_id').press('Enter');
  assert.equal((await api('GET', path)).total, 0);
  await field('card_id').press('Escape');
  await field('card_id').press('Tab');
  assert.equal(await field('trade_date').evaluate(el => el === document.activeElement), true);
  await field('trade_date').fill('2026-01-05');
  await field('quantity').fill('10');
  await form.getByLabel('Modalità prezzo').selectOption('total');
  await field('total').fill('1.234,50');
  await field('fees').fill('abc');
  await save('Registra operazione').click();
  assert.equal(await field('fees').getAttribute('aria-invalid'), 'true');
  assert.equal(await field('quantity').inputValue(), '10', 'Errore ha cancellato i dati');
  assert.equal((await api('GET', path)).total, 0);
  await field('fees').fill('2,50');
  assert((await form.locator('.transaction-total').innerText()).replaceAll('.', '').includes('1237,00'));
  const first = await submit('Registra e continua');
  assert.equal(first.price, 123.45);
  assert.equal(first.fees, 2.5);
  assert.equal((await api('GET', `/accounts/${account.id}`)).balance, 18763);
  for (const [name, value] of Object.entries({ card_id: card.name, trade_date: '2026-01-05', quantity: '', total: '', fees: '2,50' })) {
    assert.equal(await field(name).inputValue(), value, `Contesto errato: ${name}`);
  }
  await page.waitForFunction(() => document.activeElement?.getAttribute('name') === 'quantity');

  // Doppio submit sincrono: un solo eseguito e un solo movimento contabile.
  await field('quantity').fill('2,5');
  await field('total').fill('250');
  const doubleResponse = page.waitForResponse(r => r.url().endsWith(path) && r.request().method() === 'POST');
  await form.evaluate(el => { el.requestSubmit(); el.requestSubmit(); });
  assert((await doubleResponse).ok());
  await settled();
  assert.equal((await api('GET', path)).total, 2);
  assert.equal((await api('GET', `/accounts/${account.id}`)).balance, 18510.5);

  // Ripetizione: copia modificabile, mai aggiornamento dell'originale.
  await rowAction(firstRow(), 'Ripeti operazione');
  // Il modulo si apre con il cursore sulla data: si scrive solo dopo, altrimenti
  // un fuoco spostato a metà scrittura manda il testo nel campo sbagliato.
  await page.waitForFunction(() => document.activeElement?.getAttribute('name') === 'trade_date');
  assert.equal(await field('quantity').inputValue(), '2.5');
  assert.equal(await field('price').inputValue(), '100');
  await field('quantity').fill('3');
  await field('price').fill('101,25');
  await field('trade_date').fill('2026-01-06');
  await field('fees').fill('1,25');
  await form.locator('details.transaction-details > summary').click();
  await field('note').fill('Eseguito ripetuto modificato');
  const repeated = await submit();
  assert.equal(repeated.quantity, 3);
  assert.equal(repeated.price, 101.25);
  assert.equal(repeated.fees, 1.25);
  assert.equal(repeated.note, 'Eseguito ripetuto modificato');
  const originals = (await api('GET', path)).results;
  assert.equal(originals.find(row => row.id === first.id).quantity, 10);

  // Il duplicato richiede una scelta esplicita; annullare mantiene il modulo.
  await rowAction(firstRow(), 'Ripeti operazione');
  await form.locator('.transaction-duplicate').waitFor();
  await save('Registra operazione').click();
  const dialog = page.getByRole('alertdialog');
  await dialog.getByRole('button', { name: 'Torna al modulo' }).click();
  assert.equal((await api('GET', path)).total, 3);
  assert.equal(await field('quantity').inputValue(), '3');
  await save('Registra operazione').click();
  const duplicateResponse = page.waitForResponse(r => r.url().endsWith(path) && r.request().method() === 'POST');
  await dialog.getByRole('button', { name: 'Registra comunque' }).click();
  assert((await duplicateResponse).ok());
  await settled();
  assert.equal((await api('GET', path)).total, 4);

  // La propria riga non è un duplicato in modifica; errori API restano correggibili.
  const originalRow = page.locator(`tr[data-transaction-id="${first.id}"]`);
  await rowAction(originalRow, 'Modifica');
  assert.equal(await form.locator('.transaction-duplicate').count(), 0);
  await submit('Salva modifiche', 'PATCH');
  await rowAction(firstRow(), 'Ripeti operazione');
  await field('trade_date').fill('2026-01-07');
  // Risposta 422 Pydantic: errore vicino al campo e nessuna perdita dei dati.
  await context.route(`**/api${path}`, async route => {
    if (route.request().method() !== 'POST') return route.continue();
    await route.fulfill({ status: 422, contentType: 'application/json', body: JSON.stringify({ detail: [{ loc: ['body', 'quantity'], type: 'greater_than', msg: 'Input should be greater than 0' }] }) });
  });
  await submit('Registra operazione', 'POST', 422);
  assert.equal(await field('quantity').getAttribute('aria-invalid'), 'true');
  assert.equal(await field('quantity').inputValue(), '3');
  await context.unroute(`**/api${path}`);
  await field('quantity').fill('4');
  await submit();

  // Tobin tax: un campo suo sugli acquisti, conservato modificando l'operazione.
  const taxedBuy = await api('POST', path, { card_id: card.id, type: 'buy', trade_date: '2026-01-02', quantity: 1, price: 100, tax: 0.2, tax_source: 'document' });
  await page.reload();
  await settled();
  await rowAction(page.locator(`tr[data-transaction-id="${taxedBuy.id}"]`), 'Modifica');
  assert.equal(await field('tax').inputValue(), '0.2');
  await form.getByText('Tobin tax e altre imposte d’acquisto').waitFor();
  if (!await form.locator('details.transaction-details').evaluate(el => el.open)) await form.locator('details.transaction-details > summary').click();
  await field('note').fill('Con Tobin tax');
  const editedBuy = await submit('Salva modifiche', 'PATCH');
  assert.equal(editedBuy.tax, 0.2, 'La modifica di un acquisto non deve azzerarne l’imposta');

  // Imposta copiata: cambiare quantità non la deve ricalcolare silenziosamente.
  const sale = await api('POST', path, { card_id: card.id, type: 'sell', trade_date: '2026-01-08', quantity: 1, price: 200, tax: 5 });
  await page.reload();
  await settled();
  await rowAction(firstRow(), 'Ripeti operazione');
  assert.equal(await field('tax').inputValue(), '5');
  assert.equal(await form.getByLabel('Gestione imposta', { exact: true }).inputValue(), 'legacy', 'Una ritenuta positiva storica non appare come addebito automatico');
  await field('trade_date').fill('2026-01-09');
  await field('quantity').fill('2');
  await field('price').fill('210');
  assert.equal(await field('tax').inputValue(), '5');
  await form.locator('details.transaction-details > summary').click();
  assert.equal(await field('tax_rate_helper').count(), 0, 'Nessun calcolo fiscale parallelo nel modulo');
  await page.getByRole('complementary', { name: 'Anteprima fiscale' }).waitFor();
  const nextSale = await submit();
  assert.equal(nextSale.tax, 5);
  assert.notEqual(nextSale.id, sale.id);
  // Una vendita impossibile viene rifiutata dal backend e resta nel modulo.
  await rowAction(firstRow(), 'Ripeti operazione');
  await field('quantity').fill('999');
  await submit('Registra operazione', 'POST', 400);
  assert.equal(await field('quantity').inputValue(), '999');
  await field('quantity').fill('2,5');
  await field('price').fill('210,25');
  await field('fees').fill('2,50');
  if (!await form.locator('details.transaction-details').evaluate(el => el.open)) await form.locator('details.transaction-details > summary').click();

  // Verifica reale dell'impaginazione con riepilogo e dettagli aperti, nei due temi.
  for (const width of widths([1440, 375, 320])) {
    await page.setViewportSize({ width, height: 1000 });
    for (const theme of themes(['light', 'dark'])) {
      await page.emulateMedia({ colorScheme: theme });
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      const dimensions = await page.evaluate(() => ({ width: innerWidth, scroll: document.documentElement.scrollWidth }));
      assert(dimensions.scroll <= dimensions.width, `Operazioni ${width}/${theme}: overflow`);
      await page.screenshot({ path: join(out, `transactions-${width}-${theme}.png`), fullPage: true });
    }
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.emulateMedia({ colorScheme: 'light' });
  console.log('E2E operazioni OK: ticker/ISIN, decimali, saldo, continua, doppio invio, ripeti modificabile, duplicati, errori, imposta conservata anche sugli acquisti e layout.');
}
