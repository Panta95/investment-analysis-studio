// Manuale reale e percorsi documentati: nessun provider esterno, dati usa-e-getta.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { join, resolve } from 'node:path';
import { themes, widths, openNewOperation } from './coverage.mjs';

export async function checkGuide({ page, context, api, base, out }) {
  await api('POST', '/auth/login', { username: 'invarianti', password: 'invarianti-2026' });
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto(`${base}/guide`);
  // Senza argomento si apre il primo del primo capitolo, con il percorso iniziale.
  await page.locator('h2#preparazione').waitFor();
  await page.locator('.guide-journey').waitFor();
  const index = page.getByRole('navigation', { name: 'Indice della guida' });
  await index.getByRole('link', { name: 'Configura conti e investimenti' }).waitFor();
  // Ricerca nella testata, aperta con "/".
  await page.locator('body').press('/');
  const search = page.getByLabel('Cerca nella guida');
  assert(await search.evaluate(el => el === document.activeElement), 'La scorciatoia / non apre la ricerca');
  await search.fill('FINECO');
  const results = page.getByRole('region', { name: 'Risultati della ricerca' });
  await results.getByRole('link', { name: /Importa documenti Fineco, Directa e Zurich/ }).click();
  await page.locator('h2#importazioni').waitFor();
  assert.equal(new URL(page.url()).hash, '#importazioni');
  assert(await page.locator('h2#importazioni').evaluate(el => document.activeElement === el));
  assert.equal(await page.locator('.guide-article').count(), 1, 'Un articolo per volta');
  assert.equal(await index.locator('a[aria-current="location"]').innerText(), 'Importa documenti Fineco, Directa e Zurich');
  // Colonna destra: riquadri dell'articolo, collegamenti all'app, vedi anche.
  const rail = page.getByRole('complementary', { name: 'In questa pagina' });
  await rail.getByRole('button', { name: 'Verifica', exact: true }).waitFor();
  assert(await rail.locator('.guide-rail-app a').count() > 0, 'Nessun collegamento all’app');
  await page.screenshot({ path: join(out, 'guide-topic-1440-light.png'), fullPage: true, animations: 'disabled' });
  await page.reload();
  await page.locator('h2#importazioni').waitFor();
  assert((await page.locator('h2#importazioni').boundingBox()).y < 400, 'Deep link non visibile');
  // Precedente e successivo seguono l'ordine dei capitoli.
  const pager = page.getByRole('navigation', { name: 'Argomento precedente e successivo' });
  await pager.getByRole('link', { name: /Successivo/ }).click();
  await page.locator('h2#cronologia').waitFor();
  await page.goBack();
  await page.locator('h2#importazioni').waitFor();
  await index.getByRole('link', { name: 'Configura conti e investimenti' }).click();
  await page.locator('h2#preparazione').waitFor();
  await page.goBack();
  await page.locator('h2#importazioni').waitFor();
  await search.fill('liquidita');
  assert(await results.getByRole('link', { name: /Movimenti di liquidità e giroconti/ }).count());
  await search.fill('inesistente-xyz');
  await results.getByRole('status').filter({ hasText: 'Nessun argomento' }).waitFor();
  await search.press('Escape');
  await page.goto(`${base}/guide#history-guide-title`);
  await page.locator('h2#cronologia').waitFor();
  await page.goto(`${base}/guide#non-esiste`);
  await page.getByRole('status').filter({ hasText: 'Questo argomento' }).waitFor();

  // Ogni argomento e ogni link della guida deve portare a un contenuto valido.
  await page.goto(`${base}/guide`);
  await index.waitFor();
  const chapterHrefs = await index.locator(':scope > ol > li > a').evaluateAll(nodes => nodes.map(n => n.getAttribute('href')));
  const topicHrefs = new Set();
  for (const href of chapterHrefs) {
    await page.goto(`${base}${href}`);
    await page.locator('.guide-article').waitFor();
    for (const topic of await index.locator(':scope > ol > li > ul a').evaluateAll(nodes => nodes.map(n => n.getAttribute('href')))) topicHrefs.add(topic);
  }
  assert(topicHrefs.size >= 30, `Argomenti trovati nell'indice: ${topicHrefs.size}`);
  const links = new Set();
  for (const href of topicHrefs) {
    await page.goto(`${base}${href}`);
    await page.locator(`h2[id="${href.split('#')[1]}"]`).waitFor();
    assert(await page.locator('.guide-article a[href^="https://"]').evaluateAll(nodes => nodes.every(n => n.target === '_blank' && n.rel.includes('noopener'))));
    for (const link of await page.locator('.guide-article a').evaluateAll(nodes => nodes.map(n => n.getAttribute('href')))) links.add(link);
  }
  for (const href of links) {
    // Le fonti fiscali sono documentazione esterna: la suite resta offline.
    // Continuiamo a visitare tutti i collegamenti interni, verificando invece
    // protocollo e protezione della nuova scheda per i riferimenti esterni.
    if (href.startsWith('https://')) {
      assert.equal(new URL(href).protocol, 'https:');
      continue;
    }
    assert(href.startsWith('/'), `Collegamento non supportato: ${href}`);
    await page.goto(`${base}${href}`);
    if (href.startsWith('/guide#')) await page.locator(`h2[id="${href.split('#')[1]}"]`).waitFor();
    else {
      // Le pagine rifatte hanno il titolo in h1 e card con o senza titolo.
      await page.locator('main h1, main h2').first().waitFor();
      assert.equal(new URL(page.url()).pathname, new URL(href, base).pathname, `Destinazione errata: ${href}`);
    }
  }

  console.log('Guida: ricerca, collegamenti, capitoli e cronologia di navigazione OK.');

  // Conservazione dei campi e focus: aprire l'aiuto non scrive dati né cambia URL.
  async function helpRoundTrip(opener, scope, { screenshot = false } = {}) {
    const values = () => scope.locator('input, select, textarea').evaluateAll(nodes => nodes.map(n => [n.name, n.value, n.checked ?? null]));
    const before = await values();
    const revisionBefore = (await api('GET', '/history')).revision;
    const url = page.url();
    const mutations = [];
    const observe = request => {
      const fiscalPreview = request.method() === 'POST' && /^\/api\/portfolios\/[^/]+\/tax-preview$/.test(new URL(request.url()).pathname);
      if (!['GET', 'HEAD', 'OPTIONS'].includes(request.method()) && !fiscalPreview) mutations.push(request.url());
    };
    page.on('request', observe);
    await opener.click();
    // Il modulo delle operazioni è anch'esso un dialog: si cerca quello della guida.
    const dialog = page.getByRole('dialog').filter({ has: page.getByRole('button', { name: 'Chiudi guida' }) });
    await dialog.waitFor();
    assert.equal(page.url(), url);
    assert(await dialog.getByRole('button', { name: 'Chiudi guida' }).evaluate(el => el === document.activeElement));
    assert(await dialog.locator('a').evaluateAll(nodes => nodes.every(n => n.target === '_blank' && n.rel.includes('noopener'))));
    await page.keyboard.press('Shift+Tab');
    assert(await dialog.evaluate(el => el.contains(document.activeElement)), 'Focus uscito dal pannello');
    await page.keyboard.press('Tab');
    assert(await dialog.evaluate(el => el.contains(document.activeElement)), 'Focus uscito dal pannello');
    await page.keyboard.press('Control+z');
    if (screenshot) {
      for (const theme of themes(['light', 'dark'])) {
        await page.evaluate(t => { localStorage.setItem('analisi-tema', t); document.documentElement.dataset.theme = t; }, theme);
        for (const width of widths([1440, 375, 320])) {
          await page.setViewportSize({ width, height: 1000 });
          assert(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1), `Overflow pannello ${width}/${theme}`);
          await dialog.evaluate(el => { el.scrollTop = 0; });
          await page.screenshot({ path: join(out, `guide-panel-${width}-${theme}.png`), fullPage: false });
        }
      }
      await page.setViewportSize({ width: 1440, height: 1000 });
    }
    await page.keyboard.press('Escape');
    await dialog.waitFor({ state: 'detached' });
    assert.equal(page.url(), url);
    assert.deepEqual(await values(), before, 'L’aiuto ha modificato la compilazione');
    assert(await opener.evaluate(el => el === document.activeElement), 'Focus non restituito');
    page.off('request', observe);
    assert.deepEqual(mutations, [], 'L’aiuto ha inviato una modifica');
    assert.equal((await api('GET', '/history')).revision, revisionBefore, 'L’anteprima o l’aiuto ha modificato lo stato');
  }

  const card = (await api('GET', '/cards')).results.find(c => c.instrument_type === 'etf' && c.currency === 'EUR');
  assert(card);
  for (const [mode, opening, expected, type, price, fees] of [
    ['Storico', 5000, 3998, 'buy', '100', '2'],
    ['Situazione attuale', 3998, 3998, 'transfer_in', '100,20', '0']
  ]) {
    // Il conto e il portafoglio vengono creati attraverso i moduli descritti.
    await page.goto(`${base}/accounts?create=1`);
    const accountForm = page.locator('dialog.side-panel form');
    await accountForm.getByLabel('Nome', { exact: true }).fill(`Guida · ${mode}`);
    await accountForm.getByLabel('Descrizione', { exact: true }).fill('Data iniziale di riferimento: 5 gennaio 2026');
    await accountForm.getByLabel('Saldo iniziale').fill(String(opening));
    await helpRoundTrip(accountForm.locator('[data-guide-topic="saldo-iniziale"]'), accountForm);
    const createdAccount = page.waitForResponse(r => r.url().endsWith('/api/accounts') && r.request().method() === 'POST');
    await accountForm.getByRole('button', { name: 'Crea conto', exact: true }).click();
    const account = await (await createdAccount).json();
    assert(account.id);
    await page.goto(`${base}/portfolios`);
    await page.getByRole('button', { name: 'Nuovo portafoglio', exact: true }).click();
    const portfolioForm = page.locator('#create-portafoglio');
    await portfolioForm.getByLabel('Nome', { exact: true }).fill(`Guida · ${mode}`);
    await portfolioForm.locator(`select option[value="${account.id}"]`).waitFor({ state: 'attached' });
    await portfolioForm.getByLabel('Conto per la liquidità').selectOption(account.id);
    await helpRoundTrip(portfolioForm.locator('[data-guide-topic]'), portfolioForm);
    const createdPortfolio = page.waitForResponse(r => r.url().endsWith('/api/portfolios') && r.request().method() === 'POST');
    await portfolioForm.getByRole('button', { name: 'Crea portafoglio', exact: true }).click();
    const portfolio = await (await createdPortfolio).json();
    await page.getByRole('button', { name: 'Operazioni', exact: true }).click();
    await openNewOperation(page);
    const form = page.locator('.transaction-form');
    await form.locator('select').first().selectOption(type);
    await form.locator('input[role=combobox]').fill(card.name);
    await page.getByRole('option').filter({ hasText: card.name }).first().click();
    await form.getByLabel('Data', { exact: true }).fill('2026-01-05');
    await form.getByLabel('Quantità', { exact: true }).fill('10');
    await form.locator('input[name=price]').fill(price);
    await form.locator('[name=fees]').fill(fees);
    await form.locator('summary').filter({ hasText: 'Note e dettagli' }).click();
    await form.getByLabel('Note', { exact: true }).fill(`Esempio ${mode}, conservato dopo consultazione guida`);
    await helpRoundTrip(page.locator('.transaction-entry [data-guide-topic]'), form, { screenshot: type === 'transfer_in' });
    const saved = page.waitForResponse(r => r.url().endsWith(`/portfolios/${portfolio.id}/transactions`) && r.request().method() === 'POST');
    await form.getByRole('button', { name: 'Registra operazione', exact: true }).click();
    assert((await saved).ok());
    assert.equal((await api('GET', `/accounts/${account.id}`)).balance, expected);
    const performance = await api('GET', `/portfolios/${portfolio.id}/performance`);
    assert.equal(performance.positions[0].quantity, 10);
    assert.equal(performance.positions[0].cost_basis, 1002);
    assert.equal((await api('GET', `/accounts/${account.id}/movements`)).total, type === 'buy' ? 1 : 0);

    console.log(`Guida: percorso ${mode}, saldo e quantità OK.`);
    if (type === 'buy') {
      // Bozza persistente d'importazione, note non ancora salvate e righe selezionate.
      const root = resolve(import.meta.dirname, '../..');
      const python = join(process.env.VENV_DIR || join(root, 'backend/.venv'), 'bin/python');
      const document = execFileSync(python, ['-c', 'import sys; from _broker_import_support import xlsx,trade_row; sys.stdout.buffer.write(xlsx([trade_row(isin=sys.argv[1])]))', card.isin], { env: { ...process.env, PYTHONPATH: `${root}/backend:${root}/backend/tests` } });
      await page.getByRole('link', { name: 'Importa Excel / PDF', exact: true }).click();
      await page.waitForFunction(() => {
        const input = document.querySelector('input[type=file]');
        return input && !input.disabled;
      });
      const uploaded = page.waitForResponse(r => r.url().endsWith(`/portfolios/${portfolio.id}/imports`) && r.request().method() === 'POST');
      await page.locator('input[type=file]').setInputFiles({ name: 'guida-esempio.xlsx', mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', buffer: document });
      const uploadResponse = await uploaded;
      assert(uploadResponse.ok(), await uploadResponse.text());
      const row = page.locator('.import-row[data-status=ready]').first();
      await row.waitFor();
      await row.locator('input[type=checkbox]').check();
      await row.getByRole('button', { name: 'Controlla / completa' }).click();
      await row.getByLabel('Nota', { exact: true }).fill('Da confrontare con la contabile');
      await row.getByLabel('Commissioni e spese', { exact: true }).fill('3,50');
      await helpRoundTrip(page.locator('[data-guide-topic="importazioni"]'), page.locator('.import-table'));
      assert(await row.locator('input[type=checkbox]').isChecked());
    }
  }

  for (const theme of themes(['light', 'dark'])) {
    await page.evaluate(t => { localStorage.setItem('analisi-tema', t); document.documentElement.dataset.theme = t; }, theme);
    for (const width of widths([1440, 375, 320])) {
      await page.setViewportSize({ width, height: 1000 });
      await page.goto(`${base}/guide`);
      await page.locator('.guide-journey').waitFor();
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `Overflow guida ${width}/${theme}`);
      await page.screenshot({ path: join(out, `guide-${width}-${theme}.png`), fullPage: false });
      if (width < 800) {
        await page.getByLabel('Cerca nella guida').fill('cedole');
        assert(await page.getByRole('region', { name: 'Risultati della ricerca' }).getByRole('link').count());
        await page.screenshot({ path: join(out, `guide-index-${width}-${theme}.png`), fullPage: false });
      }
      await page.goto(`${base}/guide#glossario`);
      await page.locator('.guide-article').getByText('Metriche del confronto: significato e formule', { exact: true }).click();
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `Overflow formule ${width}/${theme}`);
    }
  }

  // Profilo ordinario: invito iniziale e collegamenti amministrativi assenti.
  const username = `guida-${Date.now()}`;
  await api('POST', '/users', { username, password: 'Guida-test!2026', can_delete: false });
  const ordinary = await context.browser().newContext({ viewport: { width: 1440, height: 1000 } });
  try {
    const login = await ordinary.request.post(`${base}/api/auth/login`, { data: { username, password: 'Guida-test!2026' } });
    assert(login.ok());
    const other = await ordinary.newPage();
    await other.goto(`${base}/wealth`);
    await other.getByRole('link', { name: 'Inizia dalla guida', exact: true }).waitFor();
    await other.getByRole('link', { name: 'Inizia dalla guida', exact: true }).click();
    await other.locator('h2#preparazione').waitFor();
    await other.goto(`${base}/guide#creare-portafoglio`);
    await other.locator('h2#creare-portafoglio').waitFor();
    assert.equal(await other.locator('.guide-article a[href="/instruments/new"]').count(), 0);
    await other.getByText(/chiedi all’amministratore di creare la scheda/).waitFor();
    await other.goto(`${base}/guide#export-backup`);
    await other.locator('h2#export-backup').waitFor();
    assert.equal(await other.locator('.guide-article a[href^="/users"]').count(), 0);
    await other.goto(`${base}/accounts?create=1`);
    await other.locator('dialog.side-panel [data-guide-topic="saldo-iniziale"]').click();
    const guideDialog = other.getByRole('dialog').filter({ has: other.getByRole('button', { name: 'Chiudi guida' }) });
    await guideDialog.waitFor();
    // Un cambio di rotta effettivo chiude il pannello; logout cambia anche il provider.
    await other.evaluate(() => { history.pushState({}, '', '/guide#preparazione'); dispatchEvent(new PopStateEvent('popstate')); });
    await guideDialog.waitFor({ state: 'detached' });
    await other.goto(`${base}/accounts`);
    await other.locator('[data-guide-topic="creare-conto"]').click();
    await ordinary.request.post(`${base}/api/auth/logout`);
    await other.reload();
    await other.getByRole('button', { name: 'Accedi', exact: true }).waitFor();
    assert.equal(await other.getByRole('dialog').count(), 0);
  } finally { await ordinary.close(); }
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.evaluate(() => { localStorage.setItem('analisi-tema', 'light'); document.documentElement.dataset.theme = 'light'; });
  console.log('Guida E2E OK: capitoli/link, ricerca, deep link, bozze conto/portafoglio/operazione/import, focus, ruoli, saldi e quantità dei due percorsi, layout e temi.');
}
