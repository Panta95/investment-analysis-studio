// Cronologia persistente: gestori veri, build servita e dati isolati del runner.
import assert from 'node:assert/strict';
import { join } from 'node:path';
import { rowAction, themes, widths } from './coverage.mjs';

export async function checkHistory({ page, context, api, base, out }) {
  await api('POST', '/auth/login', { username: 'invarianti', password: 'invarianti-2026' });
  const cards = (await api('GET', '/cards')).results;
  const card = cards.find(c => c.instrument_type === 'etf' && c.currency === 'EUR');
  const a = await api('POST', '/accounts', { name: 'Cronologia conto principale per investimenti e risparmi della famiglia', opening_balance: 1000 });
  const b = await api('POST', '/accounts', { name: 'Cronologia riserva', opening_balance: 500 });
  const model = await api('POST', '/portfolios', { name: 'Cronologia modello', kind: 'portfolio', allocation_mode: 'weight', positions: [{ card_id: card.id, weight_pct: 100 }] });
  const real = await api('POST', '/portfolios', { name: 'Cronologia investimenti', kind: 'real', account_id: a.id });
  const state = () => api('GET', '/history');
  const balance = async () => (await api('GET', `/accounts/${a.id}`)).balance;
  const movements = async () => (await api('GET', `/accounts/${a.id}/movements`)).results;
  const clear = async () => {
    const current = await state();
    const response = await context.request.post(`${base}/api/history/clear`, { data: { expected_revision: current.revision }, headers: { 'Idempotency-Key': crypto.randomUUID() } });
    assert(response.ok(), await response.text());
  };
  await clear();
  const undo = target => target.locator('header.app-header').getByRole('button', { name: /^Annulla:/ });
  const redo = target => target.locator('header.app-header').getByRole('button', { name: /^Ripeti:/ });
  const wait = async (predicate, message, timeout = 10000) => {
    const start = Date.now();
    while (!await predicate()) { assert(Date.now() - start < timeout, message); await page.waitForTimeout(80); }
  };
  const command = async (direction, target = page) => {
    const response = target.waitForResponse(r => r.url().endsWith(`/api/history/${direction}`) && r.request().method() === 'POST');
    await (direction === 'undo' ? undo(target) : redo(target)).click();
    const result = await response; assert(result.ok(), await result.text());
    await wait(async () => (await target.locator('.history-workspace').getAttribute('inert')) === null, 'Comando ancora in corso');
  };
  async function openHistory(target = page) {
    await target.getByRole('button', { name: /^Menu del profilo/ }).click();
    await target.getByRole('menuitem', { name: /^Cronologia/ }).click();
    await target.getByRole('dialog', { name: 'Cronologia delle modifiche' }).waitFor();
  }
  // Il modulo del movimento sta nel pannello laterale della testata del conto.
  async function movementForm(target = page) {
    if (!await target.locator('dialog.side-panel form').count()) await target.getByRole('button', { name: 'Nuovo movimento', exact: true }).click();
    return target.locator('dialog.side-panel form');
  }
  async function addMovement(amount, description = 'Movimento cronologia riservato') {
    const form = await movementForm();
    await form.getByLabel('Importo', { exact: true }).fill(String(amount));
    await form.getByLabel('Descrizione', { exact: true }).fill(description);
    const response = page.waitForResponse(r => r.url().endsWith(`/accounts/${a.id}/movements`) && r.request().method() === 'POST');
    await form.getByRole('button', { name: 'Registra movimento', exact: true }).click();
    const result = await response;
    assert(result.ok(), await result.text());
    const headers = result.request().headers(); assert(headers['idempotency-key']); assert(headers['x-history-revision']);
    await wait(() => undo(page).isEnabled(), 'Bozza ancora attiva dopo salvataggio');
    return result.json();
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto(`${base}/accounts/${a.id}`);
  const original = await addMovement(25);
  assert.equal(await balance(), 975);
  await page.getByRole('navigation', { name: 'Navigazione principale' }).getByRole('link', { name: 'Patrimonio', exact: true }).click();
  await command('undo'); assert.equal(await balance(), 1000);
  await command('redo'); assert.equal(await balance(), 975);
  assert.equal((await movements())[0].id, original.id);
  await page.reload(); await command('undo'); await command('redo');
  console.log('Cronologia: inserimento, navigazione, ricarica e identità del movimento OK.');

  // Modifica manuale: conserva ritenuta e identità attraverso i due comandi.
  await page.goto(`${base}/accounts/${a.id}`);
  await rowAction(page.locator('section.movements-card tbody tr').first(), 'Modifica movimento');
  const edit = page.locator('dialog.side-panel form');
  await edit.getByLabel('Importo', { exact: true }).fill('30');
  await edit.getByText('Imposta già trattenuta', { exact: true }).click();
  await edit.getByLabel('Ritenuta', { exact: true }).fill('2.5');
  await edit.getByRole('button', { name: 'Salva movimento', exact: true }).click();
  await wait(() => undo(page).isEnabled(), 'Modifica movimento non completata');
  await command('undo'); assert.equal((await movements())[0].tax, 0);
  await command('redo'); assert.equal((await movements())[0].tax, 2.5);

  // Giroconto: creato dal modulo, una sola azione e saldi aggiornati senza reload.
  await page.goto(`${base}/accounts`);
  await page.getByRole('button', { name: 'Giroconto', exact: true }).click();
  const transfer = page.locator('dialog.side-panel form');
  await transfer.locator('select').nth(0).selectOption(a.id);
  await transfer.locator('select').nth(1).selectOption(b.id);
  await transfer.getByLabel('Importo', { exact: true }).fill('100');
  await transfer.getByRole('button', { name: 'Registra giroconto', exact: true }).click();
  await wait(() => undo(page).isEnabled(), 'Giroconto non completato');
  assert.equal((await state()).undo_action.kind, 'transfer');
  await command('undo'); assert.equal(await balance(), 970);
  await command('redo'); assert.equal(await balance(), 870);
  console.log('Cronologia: modifica manuale con imposta e coppia di giroconto OK.');

  // Il server ripristina anche rateo e movimento derivato; nessuna POST di ricreazione.
  const transaction = await api('POST', `/portfolios/${real.id}/transactions`, { card_id: card.id, type: 'buy', trade_date: '2026-01-05', quantity: 1, price: 20 });
  await page.goto(`${base}/portfolios/real/${real.id}?tab=transactions`);
  await wait(() => undo(page).isEnabled(), 'Operazione non annullabile');
  await command('undo'); assert.equal(await balance(), 870);
  await command('redo'); assert.equal(await balance(), 850);
  assert.equal((await api('GET', `/portfolios/${real.id}/transactions`)).results[0].id, transaction.id);

  // Modello e bozza: la seconda scheda non deve sovrascrivere il testo digitato.
  // Nome e descrizione stanno in Impostazioni; la bozza si salva dalla barra in basso.
  await page.goto(`${base}/models/${model.id}?tab=settings`);
  await page.getByLabel('Nome', { exact: true }).fill('Cronologia modello aggiornato');
  assert(await undo(page).isDisabled());
  await page.getByRole('button', { name: 'Salva modello', exact: true }).click();
  await wait(() => undo(page).isEnabled(), 'Modello ancora sporco dopo salvataggio');
  const saved = await api('GET', `/portfolios/${model.id}`);
  await command('undo');
  await wait(async () => await page.getByLabel('Nome', { exact: true }).inputValue() === model.name, 'Nome non aggiornato da undo');
  await command('redo');
  assert.equal((await api('GET', `/portfolios/${model.id}`)).positions[0].id, saved.positions[0].id);
  const second = await context.newPage();
  second.on('pageerror', error => { throw error; });
  await second.goto(`${base}/models/${model.id}?tab=settings`);
  await second.getByLabel('Nome', { exact: true }).waitFor();
  await page.getByLabel('Nome', { exact: true }).fill('Bozza da conservare');
  await second.getByLabel('Nome', { exact: true }).fill('Salvato dalla seconda scheda');
  await second.getByRole('button', { name: 'Salva modello', exact: true }).click();
  await page.getByRole('button', { name: 'Rileggi i dati conservando la bozza', exact: true }).waitFor();
  assert.equal(await page.getByLabel('Nome', { exact: true }).inputValue(), 'Bozza da conservare');
  assert(await page.getByRole('button', { name: 'Salva modello', exact: true }).isDisabled());
  await page.getByRole('button', { name: 'Rileggi i dati conservando la bozza', exact: true }).click();
  await wait(async () => await page.getByRole('button', { name: 'Salva modello', exact: true }).isEnabled(), 'Riallineamento non completato');
  assert.equal(await page.getByLabel('Nome', { exact: true }).inputValue(), 'Bozza da conservare');
  await page.getByRole('button', { name: 'Scarta', exact: true }).click();
  assert.equal(await page.getByLabel('Nome', { exact: true }).inputValue(), 'Salvato dalla seconda scheda');
  await second.close();
  console.log('Cronologia: modello, posizioni, due schede e bozza conservata OK.');

  // Scorciatoie: il campo conserva il suo undo nativo; fuori dal campo opera il registro.
  const revision = (await state()).revision;
  await page.getByLabel('Nome', { exact: true }).focus(); await page.keyboard.press('Control+z');
  assert.equal((await state()).revision, revision);
  await page.getByRole('button', { name: 'Scarta', exact: true }).click().catch(() => undefined);
  await page.locator('h2').first().click();
  const shortcut = page.waitForResponse(r => r.url().endsWith('/api/history/undo') && r.request().method() === 'POST');
  await page.keyboard.press('Control+z'); assert((await shortcut).ok());
  await wait(() => redo(page).isEnabled(), 'Redo non disponibile');
  await page.locator('h2').first().click();
  const repeat = page.waitForResponse(r => r.url().endsWith('/api/history/redo') && r.request().method() === 'POST');
  await page.keyboard.press('Control+Shift+z'); assert((await repeat).ok());

  // Stato letto prima di una modifica: il comando resta vincolato a quella revisione.
  await page.goto(`${base}/wealth`); await wait(() => undo(page).isEnabled(), 'Cronologia non pronta');
  const beforeRace = await balance();
  await api('POST', `/accounts/${a.id}/movements`, { movement_date: '2026-01-05', amount: 7 });
  const conflict = page.waitForResponse(r => r.url().endsWith('/api/history/undo') && r.request().method() === 'POST');
  await undo(page).click(); assert.equal((await conflict).status(), 409);
  assert.equal(await balance(), beforeRace + 7);
  await page.locator('.history-feedback').waitFor();
  await page.screenshot({ path: join(out, 'history-conflict.png'), fullPage: false });
  for (const theme of themes(['light', 'dark'])) {
    await page.evaluate(value => { localStorage.setItem('analisi-tema', value); document.documentElement.dataset.theme = value; }, theme);
    for (const width of widths([1440, 375, 320])) {
      await page.setViewportSize({ width, height: 1000 });
      const feedback = page.getByRole('complementary', { name: 'Stato cronologia' });
      assert(await feedback.getByRole('alert').isVisible());
      await feedback.getByRole('button', { name: 'Aggiorna cronologia', exact: true }).focus();
      assert(await feedback.evaluate(node => node.contains(document.activeElement)));
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `Overflow conflitto ${width} ${theme}`);
      await page.screenshot({ path: join(out, `history-conflict-${width}-${theme}.png`), fullPage: false });
    }
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.getByRole('button', { name: 'Aggiorna cronologia', exact: true }).click();

  // Risposta persa dopo commit: il retry mantiene la stessa ricevuta.
  await page.goto(`${base}/accounts/${a.id}`);
  let lost = false; const headers = [];
  await page.route(`**/api/accounts/${a.id}/movements`, async route => {
    if (route.request().method() !== 'POST') return route.continue();
    headers.push(route.request().headers());
    if (lost) return route.continue();
    lost = true; await route.fetch(); await route.abort('failed');
  });
  const count = (await movements()).length;
  const form = await movementForm();
  await form.getByLabel('Importo', { exact: true }).fill('9');
  await form.getByRole('button', { name: 'Registra movimento', exact: true }).click();
  // Il pannello è modale: si chiude (la bozza resta) per usare la testata.
  await form.locator('.error-banner').waitFor();
  await form.getByRole('button', { name: 'Annulla compilazione', exact: true }).waitFor();
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'Riprova richiesta', exact: true }).click();
  await wait(async () => headers.length === 2 && (await movements()).length === count + 1, 'Retry non confermato');
  assert.equal(headers[0]['idempotency-key'], headers[1]['idempotency-key']);
  assert.equal(headers[0]['x-history-revision'], headers[1]['x-history-revision']);
  await page.unroute(`**/api/accounts/${a.id}/movements`);
  await (await movementForm()).getByRole('button', { name: 'Annulla compilazione', exact: true }).click();
  await wait(() => undo(page).isEnabled(), 'Bozza ancora bloccata');
  console.log('Cronologia: scorciatoie, revisione obsoleta e risposta persa senza duplicati OK.');

  // Il toast usa l'azione originale anche dopo navigazione; la scadenza non elimina la cronologia.
  const row = page.locator('tbody tr').filter({ hasText: 'Movimento cronologia riservato' });
  await rowAction(row, 'Elimina');
  await page.getByRole('alertdialog').getByRole('button', { name: 'Elimina', exact: true }).click();
  await page.locator('.undo-toast').waitFor();
  await page.getByRole('navigation', { name: 'Navigazione principale' }).getByRole('link', { name: 'Patrimonio', exact: true }).click();
  await page.getByRole('button', { name: 'Annulla cancellazione', exact: true }).click();
  await wait(async () => (await movements()).some(m => m.id === original.id), 'ID originale non ripristinato');
  await page.goto(`${base}/accounts/${a.id}`);
  await rowAction(row, 'Elimina');
  await page.getByRole('alertdialog').getByRole('button', { name: 'Elimina', exact: true }).click();
  await page.locator('.undo-toast').waitFor();
  // Una nuova azione rende il vecchio toast indisponibile, senza cambiare il bersaglio.
  const newer = await api('POST', `/accounts/${a.id}/movements`, { movement_date: '2026-01-05', amount: 3 });
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await wait(() => page.getByRole('button', { name: 'Annulla cancellazione', exact: true }).isDisabled(), 'Il toast punta a una nuova azione');
  assert(!(await movements()).some(m => m.id === original.id));
  assert((await movements()).some(m => m.id === newer.id));
  await command('undo'); await command('undo');
  await rowAction(row, 'Elimina');
  await page.getByRole('alertdialog').getByRole('button', { name: 'Elimina', exact: true }).click();
  await page.locator('.undo-toast').waitFor();
  await page.getByRole('navigation', { name: 'Navigazione principale' }).getByRole('link', { name: 'Patrimonio', exact: true }).click();
  for (const theme of themes(['light', 'dark'])) {
    await page.evaluate(value => { localStorage.setItem('analisi-tema', value); document.documentElement.dataset.theme = value; }, theme);
    for (const width of widths([1440, 375, 320])) {
      await page.setViewportSize({ width, height: 1000 });
      assert(await undo(page).isVisible()); assert(await redo(page).isVisible());
      const overflow = await page.evaluate(() => ({ width: document.documentElement.scrollWidth, viewport: innerWidth, nodes: [...document.querySelectorAll('body *')].filter(el => { const r = el.getBoundingClientRect(); return r.right > innerWidth + 1 && r.width > 0 && !el.closest('.table-scroll, .app-nav'); }).slice(0, 20).map(el => [el.tagName, el.className, el.getBoundingClientRect().right]) }));
      assert(overflow.width <= width + 1, `Overflow ${width} ${theme}: ${JSON.stringify(overflow)}`);
      await page.screenshot({ path: join(out, `history-toast-${width}-${theme}.png`), fullPage: false });
    }
  }
  await page.waitForTimeout(8200);
  assert.equal(await page.locator('.undo-toast').count(), 0);
  assert((await state()).can_undo);
  for (const theme of themes(['light', 'dark'])) {
    await page.evaluate(value => { localStorage.setItem('analisi-tema', value); document.documentElement.dataset.theme = value; }, theme);
    for (const width of widths([1440, 375, 320])) {
      await page.setViewportSize({ width, height: 1000 });
      await openHistory();
      const panel = page.getByRole('dialog', { name: 'Cronologia delle modifiche' });
      assert(await panel.getByRole('button', { name: 'Chiudi cronologia', exact: true }).evaluate(node => node === document.activeElement));
      await page.keyboard.press('Shift+Tab');
      assert(await panel.evaluate(node => node.contains(document.activeElement)), 'Il focus esce dal pannello');
      assert((await panel.innerText()).includes('100 azioni'));
      assert(!(await panel.innerText()).includes('Movimento cronologia riservato'));
      await panel.evaluate(node => Promise.all(node.getAnimations().map(animation => animation.finished)));
      const bounds = await panel.boundingBox(); assert(bounds.x >= 0 && bounds.x + bounds.width <= width + 1);
      const before = (await state()).revision; await page.keyboard.press('Control+z'); assert.equal((await state()).revision, before);
      assert.equal(await page.evaluate(() => document.documentElement.dataset.theme), theme);
      await page.screenshot({ path: join(out, `history-panel-${width}-${theme}.png`), fullPage: false });
      await page.keyboard.press('Escape');
      await panel.waitFor({ state: 'hidden' });
      await wait(async () => page.evaluate(() => document.activeElement?.getAttribute('aria-label')?.startsWith('Menu del profilo')), 'Focus non restituito al menu del profilo');
    }
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  await openHistory();
  await page.getByRole('dialog', { name: 'Cronologia delle modifiche' }).getByRole('button', { name: 'Svuota cronologia', exact: true }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Annulla', exact: true }).click();
  assert((await state()).actions.length > 0);
  const savedBalance = await balance();
  await page.getByRole('dialog', { name: 'Cronologia delle modifiche' }).getByRole('button', { name: 'Svuota cronologia', exact: true }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Svuota cronologia', exact: true }).click();
  await wait(async () => !(await state()).actions.length, 'Cronologia non svuotata');
  assert.equal(await balance(), savedBalance);
  await page.getByRole('button', { name: 'Chiudi cronologia', exact: true }).click();
  console.log('Cronologia: toast persistente tra pagine, scadenza, pannello, conferma clear e layout nei due temi OK.');

  // Polling come ripiego quando BroadcastChannel non esiste.
  const fallbackContext = await context.browser().newContext({ storageState: await context.storageState() });
  await fallbackContext.route('**/*', route => {
    assert.equal(new URL(route.request().url()).origin, new URL(base).origin);
    return route.continue();
  });
  const fallback = await fallbackContext.newPage();
  await fallback.clock.install();
  await fallback.addInitScript(() => {
    Object.defineProperty(window, 'BroadcastChannel', { value: undefined });
    window.historyVisible = true;
    Object.defineProperty(document, 'visibilityState', { get: () => window.historyVisible ? 'visible' : 'hidden' });
  });
  await fallback.goto(`${base}/accounts/${a.id}`);
  await wait(async () => !(await undo(fallback).getAttribute('aria-label')).includes('Caricamento'), 'Scheda fallback non pronta');
  let reads = 0;
  fallback.on('request', request => { if (request.url().endsWith('/api/history')) reads++; });
  await fallback.evaluate(() => { window.historyVisible = false; });
  await api('POST', `/accounts/${a.id}/movements`, { movement_date: '2026-01-05', amount: 11 });
  await fallback.clock.fastForward(16000);
  await page.waitForTimeout(150);
  assert.equal(reads, 0, 'La pagina nascosta esegue polling');
  await fallback.evaluate(() => { window.historyVisible = true; });
  await fallback.clock.fastForward(15000);
  await wait(() => undo(fallback).isEnabled(), 'Polling senza BroadcastChannel non aggiorna');
  assert(reads > 0);
  await fallbackContext.close();

  // Logout/login e cambio utente: la cronologia è personale e il DELETE rimane vietato.
  const user = `history-${Date.now()}`, password = 'History-test-2026';
  await api('POST', '/users', { username: user, password, can_delete: false });
  await page.getByRole('button', { name: /^Menu del profilo/ }).click();
  await page.getByRole('menuitem', { name: 'Esci', exact: true }).click();
  await page.getByRole('button', { name: 'Accedi', exact: true }).waitFor();
  await page.locator('input[autocomplete="username"]').fill(user);
  await page.locator('input[autocomplete="current-password"]').fill(password);
  await page.getByRole('button', { name: 'Accedi', exact: true }).click();
  await page.getByRole('navigation', { name: 'Navigazione principale' }).waitFor();
  assert.equal((await state()).actions.length, 0);
  const own = await api('POST', '/accounts', { name: 'Conto personale', opening_balance: 0 });
  const ownMovement = await api('POST', `/accounts/${own.id}/movements`, { movement_date: '2026-01-05', amount: 10 });
  await page.goto(`${base}/accounts/${own.id}`);
  assert.equal((await context.request.delete(`${base}/api/accounts/${own.id}/movements/${ownMovement.id}`)).status(), 403);
  await command('undo');
  await page.getByRole('button', { name: /^Menu del profilo/ }).click();
  await page.getByRole('menuitem', { name: 'Esci', exact: true }).click();
  await page.getByRole('button', { name: 'Accedi', exact: true }).waitFor();
  await page.locator('input[autocomplete="username"]').fill(user);
  await page.locator('input[autocomplete="current-password"]').fill(password);
  await page.getByRole('button', { name: 'Accedi', exact: true }).click();
  await page.getByRole('navigation', { name: 'Navigazione principale' }).waitFor();
  await command('redo'); assert.equal((await api('GET', `/accounts/${own.id}`)).balance, 10);
  assert(!(await state()).actions.some(action => action.label.includes('Cronologia modello')));
  await page.evaluate(() => { localStorage.setItem('analisi-tema', 'light'); document.documentElement.dataset.theme = 'light'; });
  console.log('Cronologia E2E OK: polling di ripiego, permessi, logout/login e isolamento utenti.');
}
