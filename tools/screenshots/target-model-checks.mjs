import assert from 'node:assert/strict';
import { join } from 'node:path';
import { themes, widths, chooseTheme } from './coverage.mjs';

export async function checkTargetModels({ page, context, api, base, out }) {
  const portfolio = (await api('GET', '/portfolios?kind=real')).results.find(p => p.position_count > 0);
  assert(portfolio, 'Fixture con portafoglio reale richiesta');
  const originalPortfolio = await api('GET', `/portfolios/${portfolio.id}`);
  const orgPath = `/portfolios/${portfolio.id}/organization`;
  const originalOrg = await api('GET', orgPath);
  const perf = await api('GET', `/portfolios/${portfolio.id}/performance`);
  const first = perf.positions[0];
  const second = perf.positions[1];
  assert(first && second);
  let model;
  const panel = () => page.getByRole('region', { name: 'Modello obiettivo', exact: true });
  const side = () => page.locator('dialog.side-panel');
  const bar = () => page.getByRole('region', { name: 'Modifiche non salvate' });
  async function ready() {
    await page.waitForFunction(() => document.querySelector('.portfolio-weights')?.getAttribute('aria-busy') === 'false');
  }
  async function capture(name) {
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const sizes = await page.evaluate(() => ({ width: innerWidth, scroll: document.documentElement.scrollWidth }));
    assert(sizes.scroll <= sizes.width, `${name}: overflow ${JSON.stringify(sizes)}`);
    await page.screenshot({ path: join(out, `targets-${name}.png`), fullPage: true });
    if (name.startsWith('categories-') || name.startsWith('category-detail-')) await panel().screenshot({ path: join(out, `targets-panel-${name}.png`) });
  }
  try {
    await api('PATCH', orgPath, { ...originalOrg, expected_revision: originalOrg.revision, assignments: { ...originalOrg.assignments, [first.card_id]: 'equity', [second.card_id]: 'bonds' } });
    await api('PATCH', `/portfolios/${portfolio.id}`, { target_model_id: null, model_portfolio_id: null });
    // Dalle posizioni di oggi: categorie e voci con i pesi di oggi, in decimi che sommano a 100.
    const proposal = await api('GET', `/portfolios/${portfolio.id}/target-proposal`);
    const proposed = Object.fromEntries(proposal.categories.map(c => [c.category_id, c]));
    assert.equal(proposed.equity.instruments[0].card_id, first.card_id);
    assert.equal(proposed.bonds.instruments[0].card_id, second.card_id);
    assert(Math.abs(proposal.categories.reduce((sum, c) => sum + c.weight_pct, 0) - 100) < 1e-6);
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto(`${base}/portfolios/real/${portfolio.id}?tab=actions`);
    await ready();
    // Nuovo obiettivo dalla Pianificazione: il pannello parte dalle posizioni del portafoglio.
    await panel().getByRole('button', { name: 'Nuovo obiettivo' }).click();
    await side().getByLabel('Nome', { exact: true }).fill('Target E2E · allocazione con quota libera');
    await side().locator('.recap').getByRole('img', { name: new RegExp(`Categorie di ${portfolio.name} oggi`) }).waitFor();
    await side().getByLabel('Parti da').selectOption('empty');
    await side().getByRole('checkbox', { name: /^Collegalo a/ }).check();
    await side().getByRole('button', { name: 'Continua' }).click();
    await page.waitForURL(/\/models\/targets\/new$/);
    await page.getByLabel('Aggiungi categoria').selectOption({ label: 'Azionario' });
    await page.getByLabel('Aggiungi categoria').selectOption({ label: 'Obbligazionario' });
    await page.getByLabel('Peso di Azionario', { exact: true }).fill('40');
    await page.getByLabel('Banda di Azionario', { exact: true }).fill('5');
    await page.getByLabel('Peso di Obbligazionario', { exact: true }).fill('60');
    await page.getByRole('button', { name: 'Strumento, gruppo di equivalenti in Azionario', exact: true }).click();
    const picker = page.getByRole('combobox', { name: 'Strumento, gruppo di equivalenti in Azionario', exact: true });
    await picker.fill(first.card_name);
    await picker.press('ArrowDown'); await picker.press('Enter');
    const row = page.locator(`.target-table tr[data-card-id="${first.card_id}"]`);
    await row.getByRole('textbox', { name: /^Peso di / }).fill('50');
    await row.getByRole('textbox', { name: /^Banda di / }).fill('2,5');
    assert.match(await row.innerText(), /20,0%/);
    assert.match(await page.locator('.target-table').innerText(), /Quota libera: 50,0% di Azionario/);
    await capture('editor-1440-light');
    await bar().getByRole('button', { name: 'Crea obiettivo', exact: true }).click();
    await page.waitForURL(/\/models\/targets\/(?!new)[^/]+$/);
    model = (await api('GET', '/target-models')).find(m => m.name.startsWith('Target E2E'));
    assert(model);
    const savedPortfolio = await api('GET', `/portfolios/${portfolio.id}`);
    assert.equal(savedPortfolio.target_model_id, model.id);
    // Dove sei: la posizione di oggi del portafoglio collegato, categoria per categoria.
    await page.getByRole('list', { name: `Categorie di ${portfolio.name} rispetto all'obiettivo` }).waitFor();
    const comparison = await api('GET', `/portfolios/${portfolio.id}/target-comparison`);
    const swda = comparison.rows.find(r => r.id === first.card_id);
    assert.equal(swda.target_portfolio_pct, 20);
    assert.equal(swda.tolerance_pp, 2.5);
    assert.equal(comparison.rows.find(r => r.id === second.card_id).target_pct, null);
    await page.goto(`${base}/portfolios/real/${portfolio.id}?tab=actions`); await ready();
    await page.waitForFunction(() => document.querySelector('.weights-state-summary')?.textContent.includes('Target E2E'));
    assert.equal(await panel().getByLabel('Modello obiettivo del portafoglio').inputValue(), `categories:${model.id}`);
    for (const theme of themes(['light', 'dark'])) {
      await page.setViewportSize({ width: 1440, height: 1000 });
      await chooseTheme(page, theme === 'light' ? 'Chiaro' : 'Scuro');
      for (const width of widths([1440, 375, 320])) {
        await page.setViewportSize({ width, height: 1000 });
        await capture(`categories-${width}-${theme}`);
        // Gli strumenti stanno sotto la loro categoria, misurati su di essa.
        assert.match(await panel().locator('.plan-table').innerText(), /su Azionario/);
      }
    }
    await page.setViewportSize({ width: 1440, height: 1000 });
    await panel().getByRole('link', { name: 'Modifica modello' }).click();
    const nameField = page.getByRole('textbox', { name: 'Nome', exact: true });
    await nameField.waitFor();
    assert.match(await page.locator('.target-page').innerText(), new RegExp(`Pianificazione di ${portfolio.name}`));
    await nameField.fill('Bozza conservata');
    const concurrent = await api('PUT', `/target-models/${model.id}`, { ...model, name: 'Target E2E aggiornato altrove', expected_revision: model.revision });
    await bar().getByRole('button', { name: 'Salva obiettivo', exact: true }).click();
    await bar().getByRole('button', { name: "Ricarica l'obiettivo salvato" }).waitFor();
    assert.equal(await nameField.inputValue(), 'Bozza conservata');
    await bar().getByRole('button', { name: "Ricarica l'obiettivo salvato" }).click();
    await page.waitForFunction(() => document.querySelector('.target-page input[maxlength="160"]')?.value === 'Target E2E aggiornato altrove');
    // Categorie piatte: niente ripartizione azionaria, Tattico distinto da Materie prime.
    const addable = await page.getByLabel('Aggiungi categoria').locator('option').allInnerTexts();
    assert(addable.includes('Tattico') && addable.includes('Materie prime'), addable.join(', '));
    await page.getByLabel('Banda di Azionario', { exact: true }).fill('3');
    await bar().getByRole('button', { name: 'Salva obiettivo', exact: true }).click();
    await page.getByRole('status').filter({ hasText: 'Obiettivo salvato' }).waitFor();
    model = await api('GET', `/target-models/${model.id}`);
    assert.equal(model.revision, concurrent.revision + 1);
    assert.equal(model.categories.find(c => c.category_id === 'equity').tolerance_pp, 3);
    for (const theme of themes(['light', 'dark'])) {
      await page.setViewportSize({ width: 1440, height: 1000 });
      await chooseTheme(page, theme === 'light' ? 'Chiaro' : 'Scuro');
      for (const width of widths([375, 320])) { await page.setViewportSize({ width, height: 1000 }); await capture(`editor-${width}-${theme}`); }
    }
    // Stress only the read response, keeping the saved fixture untouched.
    const stress = { ...comparison, rows: [...comparison.rows.filter(r => r.kind === 'category'), ...Array.from({ length: 120 }, (_, i) => ({ ...swda, id: `stress-${i}`, label: `Strumento ${i} · denominazione molto estesa del fondo di investimento internazionale`, portfolio_pct: 100 / 120 }))] };
    const pattern = `**/api/portfolios/${portfolio.id}/target-comparison`;
    await page.route(pattern, route => route.fulfill({ json: stress }));
    await page.goto(`${base}/portfolios/real/${portfolio.id}?tab=actions`); await ready();
    await panel().locator('.plan-table').waitFor();
    for (const theme of themes(['light', 'dark'])) {
      await page.setViewportSize({ width: 1440, height: 1000 });
      await chooseTheme(page, theme === 'light' ? 'Chiaro' : 'Scuro');
      for (const width of widths([1440, 375, 320])) { await page.setViewportSize({ width, height: 1000 }); await capture(`stress-${width}-${theme}`); }
    }
    assert((await panel().locator('.plan-table tbody tr').count()) >= 120, 'Stress: righe mancanti nel confronto');
    await page.unroute(pattern);
    await page.goto(`${base}/models`);
    await page.getByRole('link', { name: model.name, exact: true }).waitFor();
    // A linked model cannot be deleted, and the user receives an actionable message.
    const denied = await context.request.delete(`${base}/api/target-models/${model.id}?expected_revision=${model.revision}`);
    assert.equal(denied.status(), 409);
    console.log('Obiettivi: proposta dalle posizioni, pagina, associazione, calcoli, conflitti e layout verificati.');
  } catch (error) {
    await page.screenshot({ path: join(out, 'targets-failure.png'), fullPage: true });
    throw error;
  } finally {
    await page.keyboard.press('Escape');
    await api('PATCH', `/portfolios/${portfolio.id}`, { target_model_id: originalPortfolio.target_model_id ?? null, model_portfolio_id: originalPortfolio.model_portfolio_id ?? null });
    const latestOrg = await api('GET', orgPath);
    await api('PATCH', orgPath, { ...originalOrg, expected_revision: latestOrg.revision });
    if (model) { const latest = await api('GET', `/target-models/${model.id}`); await api('DELETE', `/target-models/${model.id}?expected_revision=${latest.revision}`); }
    await page.setViewportSize({ width: 1440, height: 1000 });
    await chooseTheme(page, 'Chiaro');
  }
}
