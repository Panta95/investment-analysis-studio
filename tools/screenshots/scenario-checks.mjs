import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { factorMenu, themes, widths } from './coverage.mjs';

export async function checkFactorScenarios({ page, api, out, model, analysis }) {
  const nav = page.getByRole('navigation', { name: "Risultati dell'analisi fattoriale" });
  const tab = name => nav.getByRole('button', { name: new RegExp(`^${name}`) });
  await tab('Scenari').click();
  const panel = page.getByRole('region', { name: 'Scenari', exact: true });
  const modelBefore = await api('GET', `/portfolios/${model.id}`);
  const compare = panel.getByRole('switch', { name: 'Confronta con un modello' });
  if (await compare.getAttribute('aria-checked') !== 'true') await compare.click();
  await panel.getByLabel('Modello da confrontare', { exact: true }).selectOption(model.id);
  await panel.getByLabel('Ribilanciamento del modello', { exact: true }).selectOption('none');
  const shock = panel.getByRole('switch', { name: /^Shock ipotetici/ });
  await shock.click();
  const shocks = panel.getByRole('textbox', { name: /^Shock / });
  await shocks.nth(0).fill('-20,5');
  await shocks.nth(1).fill('3');
  async function calculate() {
    const pending = page.waitForResponse(r => r.url().endsWith('/factor-analysis/scenarios') && r.request().method() === 'POST');
    await panel.getByRole('button', { name: 'Calcola gli scenari', exact: true }).click();
    const response = await pending;
    assert.equal(response.status(), 200, await response.text());
    await panel.locator('.fa-scen-results:not(.is-stale) .card').first().waitFor();
    await panel.locator('[aria-busy="false"].fa-scen-results').waitFor();
    return response.json();
  }
  // Il cambio scheda durante una richiesta non annulla lo scenario né perde i campi.
  let release;
  let intercepted;
  const gate = new Promise(resolve => { release = resolve; });
  const started = new Promise(resolve => { intercepted = resolve; });
  await page.route('**/api/factor-analysis/scenarios', async route => {
    intercepted(); await gate; await route.continue();
  }, { times: 1 });
  const pending = calculate();
  await started;
  await tab('Risultati').click();
  release();
  await tab('Scenari').click();
  const result = await pending;
  let extraRequests = 0;
  const count = request => { if (request.method() === 'POST' && request.url().includes('/factor-analysis')) extraRequests++; };
  page.on('request', count);
  await tab('Contributi').click();
  await tab('Scenari').click();
  await panel.getByRole('region', { name: 'Impatto degli shock ipotetici' }).waitFor();
  assert.equal(await shocks.nth(0).inputValue(), '-20,5');
  assert.equal(extraRequests, 0, 'Cambio scheda ha ricalcolato lo scenario');
  page.off('request', count);
  assert.equal(result.configuration.shock.values[analysis.factors[0].key], -.205);
  assert.equal(result.objective.target.rebalancing, 'none');
  assert.equal(result.primary_history.actual_kind, 'observed_twr');
  assert.equal(result.objective_history.actual_kind, 'composition_simulation');
  assert.equal(result.primary_history.expected_periods, 2);
  assert.equal(result.primary_history.status, 'available');
  assert.deepEqual(result.primary.sample.map(p => [p.start_date,p.end_date,p.factors,p.risk_free_return]), result.objective.sample.map(p => [p.start_date,p.end_date,p.factors,p.risk_free_return]));
  const beta = Object.fromEntries(result.primary.fit.coefficients.map(c => [c.name,c.estimate]));
  const impact = Object.entries(result.configuration.shock.values).reduce((sum,[key,value]) => sum + beta[key]*value,0);
  assert(Math.abs(impact - result.primary_shock.total_impact) < 1e-12);
  assert(Math.abs(result.active_risk.reconciliation_error) < 1e-12);
  assert(await panel.getByRole('region', { name: 'Rischio rispetto al modello' }).isVisible());
  await panel.getByText('Mese per mese', { exact: true }).click();
  await panel.getByText('Fonti e campioni degli scenari', { exact: true }).click();
  const download = page.waitForEvent('download');
  await factorMenu(page, 'Esporta gli scenari');
  await (await download).saveAs(join(out, 'scenarios-export.json'));
  assert.deepEqual(JSON.parse(readFileSync(join(out, 'scenarios-export.json'), 'utf8')), result);
  for (const theme of themes(['light', 'dark'])) {
    await page.evaluate(value => { document.documentElement.dataset.theme = value; }, theme);
    for (const width of widths([1440, 375, 320])) {
      await page.setViewportSize({ width, height: 1000 });
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Scenari ${theme} ${width}: overflow`);
      await panel.screenshot({ path: join(out, `scenarios-${theme}-${width}.png`) });
      await panel.getByRole('region', { name: 'Impatto degli shock ipotetici', exact: true }).screenshot({ path: join(out, `scenario-shocks-${theme}-${width}.png`) });
    }
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.evaluate(() => { document.documentElement.dataset.theme = 'light'; });
  // Un episodio fuori dal campione non si sceglie e dice perché.
  const crisis = panel.getByRole('radio', { name: /Crisi finanziaria/ });
  assert(await crisis.isDisabled(), 'Episodio fuori dal campione selezionabile');
  assert(await panel.getByText(/fuori dal campione, che inizia a/).first().isVisible());
  // Un periodo personalizzato fuori dal campione resta senza ricostruzione, ma con gli shock.
  await panel.getByRole('radio', { name: /Periodo personalizzato/ }).check();
  await panel.getByLabel('Scenario dal', { exact: true }).fill('2008-09-01');
  await panel.getByLabel('Scenario al', { exact: true }).fill('2009-03-31');
  assert(await panel.locator('.fa-scen-results.is-stale').isVisible(), 'Risultati non spenti cambiando lo scenario');
  const unavailable = await calculate();
  assert.equal(unavailable.primary_history.status, 'unavailable');
  assert.equal(unavailable.primary_history.actual_compounded_return, null);
  assert.notEqual(unavailable.primary_shock, null);
  await panel.screenshot({ path: join(out, 'scenarios-unavailable.png') });
  await panel.getByLabel('Scenario dal', { exact: true }).fill('2020-02-01');
  await panel.getByLabel('Scenario al', { exact: true }).fill('2020-03-31');
  const custom = await calculate();
  assert.deepEqual(custom.primary_history, result.primary_history);
  assert.equal(custom.historical_window.context_source, null);
  await compare.click();
  await shock.click();
  const historicalOnly = await calculate();
  assert.equal(historicalOnly.primary_shock, null);
  assert.equal(historicalOnly.objective, null);
  await shock.click();
  await shocks.nth(0).fill('non numerico');
  let sent = 0;
  const watch = request => { if (request.url().endsWith('/factor-analysis/scenarios')) sent++; };
  page.on('request', watch);
  await panel.getByRole('button', { name: 'Calcola gli scenari', exact: true }).click();
  await panel.getByRole('alert').waitFor();
  page.off('request', watch);
  assert.equal(sent, 0, 'Shock non numerico inviato al backend');
  assert.deepEqual(await api('GET', `/portfolios/${model.id}`), modelBefore);
  console.log('Scenari E2E OK: episodio coperto, fuori campione spento, personalizzato, shock con decimali italiani, modello sul campione comune, export dal menu, risultati superati spenti, nessuna modifica.');
}
