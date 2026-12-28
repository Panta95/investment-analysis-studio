import { checkWorkspaceRefinements } from './workspace-refinement-checks.mjs';
import assert from 'node:assert/strict';
import { join } from 'node:path';
import { writeFileSync } from 'node:fs';
import { addToComparison, MOBILE, openFactorConfig, pick, themes, widths } from './coverage.mjs';

export async function checkOrganization({ page, context, api, base, out, card, portfolio }) {
  const measurements = [];
  async function capture(name) {
    await page.waitForLoadState('networkidle');
    const dimensions = await page.evaluate(() => ({ width: innerWidth, scroll: document.documentElement.scrollWidth }));
    assert(dimensions.scroll <= dimensions.width, `${name}: overflow ${JSON.stringify(dimensions)}`);
    measurements.push({ name, ...dimensions });
    await page.screenshot({ path: join(out, `organization-${name}.png`), fullPage: true });
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`${base}/analysis`);
  // Il test è indipendente dai confronti eseguiti prima nella stessa suite.
  await page.evaluate(() => {
    for (const key of Object.keys(sessionStorage)) if (key.startsWith('investimenti:analysis-draft:')) sessionStorage.removeItem(key);
  });
  await page.reload();
  await addToComparison(page, card.name);
  await page.getByRole('group', { name: 'Periodo', exact: true }).getByRole('button', { name: '3 anni', exact: true }).click();
  await page.getByRole('group', { name: 'Valuta di misura' }).getByRole('button', { name: 'Di quotazione', exact: true }).click();
  const analysisNav = page.getByRole('navigation', { name: 'Sezioni di analisi' });
  await analysisNav.getByRole('link', { name: 'Dati e fonti', exact: true }).click();
  await analysisNav.getByRole('link', { name: 'Confronto', exact: true }).click();
  await page.locator('.sel-chip').first().waitFor();
  assert.equal(await page.locator('.sel-chip').count(), 1, 'Selezione persa passando dalle fonti');
  await page.reload();
  await page.locator('.sel-chip').first().waitFor();
  assert.equal(await page.getByRole('group', { name: 'Periodo', exact: true }).getByRole('button', { name: '3 anni', exact: true }).getAttribute('aria-pressed'), 'true', 'Periodo perso al reload');
  assert.equal(await page.getByRole('group', { name: 'Valuta di misura' }).getByRole('button', { name: 'Di quotazione', exact: true }).getAttribute('aria-pressed'), 'true');
  assert.equal(await page.locator('.cmp-body .svg-chart').count(), 0, 'Risultato presentato senza ricalcolo');

  for (const width of widths([1440, 375, 320])) {
    await page.setViewportSize({ width, height: 900 });
    for (const colorScheme of themes(['light', 'dark'])) {
      await page.emulateMedia({ colorScheme });
      await page.goto(`${base}/analysis`);
      const button = page.getByRole('button', { name: 'Calcola', exact: true });
      await button.waitFor();
      const box = await button.boundingBox();
      assert(box.y + box.height <= 900, `Calcolo fuori dalla prima schermata a ${width}`);
      await capture(`analysis-${width}-${colorScheme}`);
      await page.goto(`${base}/portfolios/real/${portfolio.id}`);
      const views = page.getByRole('navigation', { name: 'Viste del portafoglio' });
      const planning = views.getByRole('button', { name: 'Pianificazione', exact: true });
      await planning.waitFor();
      const planningBox = await planning.boundingBox();
      assert(planningBox.x >= 0 && planningBox.x + planningBox.width <= width && planningBox.y < 600, 'Pianificazione non immediatamente visibile');
      const accounts = page.getByRole('navigation', { name: 'Sezioni del patrimonio' }).getByRole('link', { name: 'Conti e intermediari', exact: true });
      const accountsBox = await accounts.boundingBox();
      assert(accountsBox.x >= 0 && accountsBox.x + accountsBox.width <= width, 'Conti fuori schermo');
      await capture(`portfolio-${width}-${colorScheme}`);
      await planning.click();
      assert.equal(new URL(page.url()).searchParams.get('tab'), 'actions');
    }
  }
  await page.setViewportSize({ width: MOBILE ? 375 : 1440, height: 900 });
  await page.emulateMedia({ colorScheme: 'light' });
  for (const [route, name] of [['portfolios', 'portafoglio'], ['models', 'modello'], ['groups', 'gruppo'], ['accounts', 'conto']]) {
    await page.goto(`${base}/${route}`);
    await page.waitForLoadState('networkidle');
    // In assenza di elementi il modulo può essere già aperto: chiuderlo prova anche tale percorso.
    // Portafogli, conti e gruppi aprono il modulo nel pannello laterale, i modelli sotto l'elenco.
    const editor = page.locator('.collection-editor, dialog.side-panel');
    if (await editor.count()) await editor.getByRole('button', { name: 'Chiudi', exact: true }).click();
    // I modelli hanno un solo "Nuovo" con menu: il modulo si apre dalla voce, il focus torna al menu.
    const opener = page.getByRole('button', { name: route === 'models' ? 'Nuovo' : `Nuovo ${name}`, exact: true });
    await opener.click();
    if (route === 'models') await page.getByRole('menuitem', { name: 'Portafoglio modello' }).click();
    await editor.waitFor();
    assert(await editor.locator('input').first().evaluate(el => el === document.activeElement), `Focus editor ${route}`);
    await capture(`editor-${route}`);
    await editor.getByRole('button', { name: 'Chiudi', exact: true }).click();
    assert.equal(await editor.count(), 0);
    assert(await opener.evaluate(el => el === document.activeElement), `Focus non restituito ${route}`);
    await capture(`list-${route}`);
  }

  // Un archivio irraggiungibile non deve sembrare un conto da creare.
  await page.route('**/api/accounts', route => route.fulfill({ status: 503, json: { detail: 'Conti temporaneamente non disponibili' } }));
  await page.goto(`${base}/portfolios`);
  await page.getByRole('button', { name: 'Nuovo portafoglio', exact: true }).click();
  await page.getByRole('alert').filter({ hasText: 'Impossibile caricare i conti' }).waitFor();
  assert.equal(await page.getByRole('link', { name: 'Crea conto', exact: true }).count(), 0);
  await page.unroute('**/api/accounts');
  await page.getByRole('button', { name: 'Riprova caricamento conti', exact: true }).click();
  await page.locator('#create-portafoglio select option').nth(1).waitFor({ state: 'attached' });
  assert.equal(await page.getByRole('alert').count(), 0);

  // Le card dei portafogli: le voci da fare del backend e la scorciatoia per registrare.
  await page.goto(`${base}/portfolios`);
  const portfolioCard = page.getByRole('article', { name: portfolio.name, exact: true });
  await portfolioCard.getByText('Da fare', { exact: true }).waitFor();
  const cardData = (await api('GET', '/real-portfolios/overview')).portfolios.find(p => p.id === portfolio.id);
  assert.equal(await portfolioCard.locator('.pf-item').count(), Math.max(1, cardData.todo.length), 'Voci da fare della card');
  await capture('portfolio-cards');
  await portfolioCard.getByRole('link', { name: 'Operazione', exact: true }).click();
  await page.locator('dialog.side-panel form.transaction-form').waitFor();
  assert.equal(new URL(page.url()).searchParams.get('tab'), 'transactions');
  assert.equal(new URL(page.url()).searchParams.get('new'), null, 'Il modulo aperto dalla card non si riapre al ricaricamento');
  await page.getByRole('button', { name: 'Chiudi il modulo (la bozza resta)', exact: true }).click();

  await page.goto(`${base}/analysis/factor-models?portfolio=${portfolio.id}`);
  let factorPanel = await openFactorConfig(page);
  await factorPanel.getByLabel('Fonte fattore 1', { exact: true }).selectOption(`card:${card.id}`);
  await pick(factorPanel, 'Rendimenti', 'Settimanali');
  await factorPanel.getByRole('button', { name: 'Applica senza calcolare', exact: true }).click();
  await analysisNav.getByRole('link', { name: 'Dati e fonti', exact: true }).click();
  await analysisNav.getByRole('link', { name: 'Analisi fattoriale', exact: true }).click();
  factorPanel = await openFactorConfig(page);
  assert.equal(await factorPanel.getByLabel('Portafoglio da analizzare', { exact: true }).inputValue(), portfolio.id);
  assert.equal(await factorPanel.getByLabel('Fonte fattore 1', { exact: true }).inputValue(), `card:${card.id}`);
  assert.equal(await factorPanel.getByRole('group', { name: 'Rendimenti', exact: true }).getByRole('button', { name: 'Settimanali' }).getAttribute('aria-pressed'), 'true');
  await capture('factor-restored');
  await factorPanel.getByRole('button', { name: 'Annulla', exact: true }).click();

  await checkWorkspaceRefinements({ page, api, base, out, portfolio });

  // Cambio utente nello stesso browser: nessuna selezione o risultato ereditato.
  const username = `ux-${Date.now()}`;
  const password = 'Workspace-test-2026';
  await api('POST', '/users', { username, password, can_delete: false });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.getByRole('button', { name: /^Menu del profilo/ }).click();
  await page.getByRole('menuitem', { name: 'Esci', exact: true }).click();
  await page.getByRole('button', { name: 'Accedi', exact: true }).waitFor();
  assert.equal(await page.evaluate(() => Object.keys(sessionStorage).filter(key => key.startsWith('investimenti:analysis-draft:') || key.startsWith('investimenti:factor-draft:')).length), 0);
  await page.locator('input[autocomplete="username"]').fill(username);
  await page.locator('input[autocomplete="current-password"]').fill(password);
  await page.getByRole('button', { name: 'Accedi', exact: true }).click();
  await page.getByRole('navigation', { name: 'Navigazione principale' }).waitFor();
  await page.goto(`${base}/analysis`);
  await page.locator('.cmp-empty').waitFor();
  assert.equal(await page.locator('.sel-chip').count(), 0, 'Bozza ereditata da altro utente');
  await page.goto(`${base}/analysis/factor-models`);
  const strangerPanel = await openFactorConfig(page);
  assert.equal(await strangerPanel.getByLabel('Portafoglio da analizzare', { exact: true }).inputValue(), '');
  await strangerPanel.getByRole('button', { name: 'Annulla', exact: true }).click();
  await page.goto(`${base}/portfolios`);
  await page.getByRole('link', { name: 'Crea conto', exact: true }).click();
  await page.locator('dialog.side-panel form').waitFor();
  await page.getByPlaceholder('Es. Conto BancoPosta').fill('Conto nuovo utente');
  await page.getByRole('button', { name: 'Crea conto', exact: true }).click();
  await page.getByRole('link', { name: 'Conto nuovo utente', exact: true }).waitFor();
  assert.equal(await page.getByRole('button', { name: 'Elimina', exact: true }).count(), 0);
  await capture('member-first-account');
  writeFileSync(join(out, 'organization-measurements.json'), JSON.stringify(measurements, null, 2));
  console.log('Organizzazione OK: bozze e logout, navigazione visibile, azioni iniziali, elenchi/editor, posizioni mobile, utente non amministratore.');
}
