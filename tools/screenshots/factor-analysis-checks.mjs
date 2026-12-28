import assert from 'node:assert/strict';
import { join } from 'node:path';
import { readFileSync } from 'node:fs';
import { checkFactorViews, checkFactorViewLinks } from './factor-view-checks.mjs';
import { checkFactorScenarios } from './scenario-checks.mjs';
import { factorMenu, openFactorConfig, pick, themes, widths } from './coverage.mjs';

function checkAttribution(result) {
  const { returns, risk } = result.attribution;
  const close = (a, b) => assert(Math.abs(a - b) < 1e-10 * Math.max(1, Math.abs(b)), `${a} != ${b}`);
  const sum = values => values.reduce((a, b) => a + b, 0);
  assert.equal(returns.periods.length, result.sample.length);
  let wealth = 1;
  for (const [i, period] of returns.periods.entries()) {
    const sample = result.sample[i];
    assert.equal(period.end_date, sample.end_date);
    close(sum(Object.values(period.contributions)), sample.portfolio_return);
    close(period.wealth_before, wealth);
    wealth *= 1 + sample.portfolio_return;
    close(sum(Object.values(period.cumulative_contributions)), wealth - 1);
    assert.equal(period.contributions.risk_free ?? null, sample.risk_free_return);
  }
  close(returns.compounded_return, wealth - 1);
  close(sum(Object.values(returns.linked_contributions)), wealth - 1);
  close(sum(risk.contributions.map(c => c.variance_contribution)), risk.variance);
  close(risk.systematic_variance + risk.residual_variance + 2 * risk.systematic_residual_covariance, risk.variance);
  close(risk.variance + risk.risk_free_variance + 2 * risk.risk_free_target_covariance, risk.total_return_variance);
  assert.equal(risk.return_basis, result.return_basis);
}

export async function checkFactorAnalysis({ page, api, base, out, cards }) {
  const assets = cards.filter(c => c.instrument_type === 'etf' && c.currency === 'EUR');
  const portfolio = await api('POST', '/portfolios', { name: 'E2E multifattoriale', kind: 'real' });
  await api('POST', `/portfolios/${portfolio.id}/transactions`, { card_id: assets[0].id, type: 'buy', trade_date: '2019-01-02', quantity: 100, price: 100 });
  const model = await api('POST', '/portfolios', { name: 'E2E modello fattoriale', kind: 'portfolio', allocation_mode: 'weight', positions: assets.slice(0,2).map(c => ({ card_id: c.id, weight_pct: 50 })) });
  const lines = ['date,value'];
  for (let i = 0; i < 198; i++) {
    const day = new Date(Date.UTC(2010, i+1, 0));
    lines.push(`${day.toISOString().slice(0,10)},${.02*Math.sin(i*.71)+.01*Math.cos(i*.23)}`);
  }
  const input = { metadata: { name: 'E2E stile sintetico', kind: 'long_short', frequency: 'monthly', unit: 'decimal', currency: 'EUR', hedging: 'not_applicable', source: 'Fixture E2E sintetica' }, csv_text: lines.join('\n') };
  const preview = await api('POST', '/factor-series/import/preview', input);
  const factor = await api('POST', '/factor-series/import', { ...input, preview_digest: preview.digest });
  await page.goto(`${base}/analysis/factor-models?portfolio=${portfolio.id}`);
  const body = page.locator('.fa-body');
  // Arrivando da un portafoglio senza fattori, il pannello si apre da solo.
  const panel = page.locator('dialog.side-panel');
  await panel.waitFor();
  await openFactorConfig(page);
  assert.equal(await body.count(), 0, 'Risultati mostrati prima del calcolo');
  await pick(panel, 'Tipo di modello', 'Multi-asset');
  await panel.getByLabel('Fonte fattore 1', { exact: true }).selectOption(`card:${assets[1].id}`);
  await panel.getByLabel('Fonte fattore 2', { exact: true }).selectOption(`series:${factor.id}`);
  const checked = page.waitForResponse(r => r.url().endsWith('/factor-analysis/check') && r.request().method() === 'POST');
  await panel.getByLabel('Ruolo 2', { exact: true }).selectOption('style');
  await panel.getByLabel('Al', { exact: true }).fill('2026-06-30');
  const check = await checked;
  assert.equal(check.status(), 200, await check.text());
  // Il controllo della storia dice quanti periodi userà il calcolo, prima di farlo.
  await panel.locator('.verdict.ok').waitFor();
  await panel.screenshot({ path: join(out, 'factor-config-panel.png') });

  async function calculate(expected = 200) {
    const pending = page.waitForResponse(r => new URL(r.url()).pathname === '/api/factor-analysis' && r.request().method() === 'POST');
    if (await panel.isVisible()) await panel.getByRole('button', { name: 'Calcola', exact: true }).click();
    else await page.locator('.page-head-actions').getByRole('button', { name: 'Calcola', exact: true }).click();
    const response = await pending;
    assert.equal(response.status(), expected, await response.text());
    const result = await response.json();
    if (expected === 200) {
      await page.locator('.fa-body:not(.is-stale)').waitFor();
      await page.getByText(/^calcolata il /).waitFor();
      checkAttribution(result);
    }
    return result;
  }
  const actual = await calculate();
  assert.equal(actual.fit.coefficients.length, 3);
  assert.equal(actual.comparison.fit.observations, actual.fit.observations);
  assert.equal(actual.validation.status, 'available');
  assert.equal((await check.json()).observations, actual.fit.observations, 'Il controllo della storia non coincide con il calcolo');
  await checkFactorViews({ page, base, out, result: actual, model });

  // Salva: il titolo diventa la configurazione.
  await factorMenu(page, 'Salva configurazione');
  await panel.getByLabel('Nome della configurazione', { exact: true }).fill('E2E fattori salvati');
  const save = page.waitForResponse(r => r.url().endsWith('/factor-analysis/configurations') && r.request().method() === 'POST');
  await panel.getByRole('button', { name: 'Salva configurazione', exact: true }).click();
  assert.equal((await save).status(), 200);
  await page.getByRole('button', { name: 'E2E fattori salvati: altre configurazioni', exact: true }).waitFor();
  assert(await page.getByText('Configurazione salvata', { exact: true }).isVisible());

  const nav = page.getByRole('navigation', { name: "Risultati dell'analisi fattoriale" });
  await nav.getByRole('button', { name: 'Contributi', exact: true }).click();
  const contributions = page.getByRole('region', { name: 'Contributi', exact: true });
  await contributions.getByText('Contributi mese per mese', { exact: true }).click();
  await contributions.getByLabel('Periodo da esaminare', { exact: true }).selectOption('0');
  assert.equal(await contributions.locator('tfoot td').first().innerText(), 'E2E multifattoriale');
  await contributions.getByText('Covarianze e riconciliazione', { exact: true }).click();
  const download = page.waitForEvent('download');
  await factorMenu(page, "Esporta l'analisi");
  await (await download).saveAs(join(out, 'multifactor-export.json'));
  const exported = JSON.parse(readFileSync(join(out, 'multifactor-export.json'), 'utf8'));
  assert.deepEqual(exported.attribution, actual.attribution);
  for (const theme of themes(['light','dark'])) {
    await page.evaluate(value => { document.documentElement.dataset.theme = value; }, theme);
    for (const width of widths([1440, 375, 320])) {
      await page.setViewportSize({ width, height: 950 });
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Analisi fattoriale ${theme} ${width}: overflow`);
      assert(await contributions.locator('.fa-diverging .contrib-bar > span').evaluateAll(bars => bars.some(bar => {
        const color = getComputedStyle(bar).backgroundColor;
        return color !== 'transparent' && color !== 'rgba(0, 0, 0, 0)' && bar.getBoundingClientRect().width > 0;
      })), `Contributi ${theme} ${width}: barre non visibili`);
      await nav.getByRole('button', { name: 'Risultati', exact: true }).click();
      await page.getByRole('region', { name: 'Risultati', exact: true }).screenshot({ path: join(out, `multifactor-${theme}-${width}.png`) });
      await nav.getByRole('button', { name: 'Contributi', exact: true }).click();
      await contributions.screenshot({ path: join(out, `attribution-${theme}-${width}.png`) });
    }
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.evaluate(() => { document.documentElement.dataset.theme = 'light'; });

  // Una modifica applicata senza calcolare spegne i risultati, che restano visibili.
  await openFactorConfig(page);
  await panel.getByLabel('Finestra mobile', { exact: true }).selectOption('48');
  await panel.getByRole('button', { name: 'Applica senza calcolare', exact: true }).click();
  await page.locator('.fa-body.is-stale').waitFor();
  assert(await page.getByText('da ricalcolare', { exact: true }).isVisible());
  assert(await page.getByText('modificata, non salvata', { exact: true }).isVisible());

  await openFactorConfig(page);
  await pick(panel, 'Che cosa analizzare', 'La composizione di oggi');
  const current = await calculate();
  assert.equal(current.target.weights.length, 1);
  assert.equal(current.target.weights[0].weight_pct, 100);
  assert.deepEqual(current.target.excluded, []);
  await openFactorConfig(page);
  await panel.getByLabel('Portafoglio da analizzare', { exact: true }).selectOption(model.id);
  assert(await panel.getByText('La simulazione del modello', { exact: true }).isVisible());
  const simulated = await calculate();
  assert.equal(simulated.target.weights.length, 2);
  assert.equal(simulated.configuration.perspective, 'model');

  // Riaprire la configurazione salvata chiede di lasciare le modifiche.
  await page.getByRole('button', { name: 'E2E fattori salvati: altre configurazioni', exact: true }).click();
  await page.getByRole('menuitem', { name: /^E2E fattori salvati/ }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Lascia le modifiche', exact: true }).click();
  await openFactorConfig(page);
  assert.equal(await panel.getByLabel('Portafoglio da analizzare', { exact: true }).inputValue(), portfolio.id);
  assert.equal(await panel.getByRole('group', { name: 'Che cosa analizzare' }).getByRole('button', { name: 'Lo storico effettivo' }).getAttribute('aria-pressed'), 'true');
  const reloaded = await calculate();
  assert.deepEqual(reloaded.sample, actual.sample);
  assert.deepEqual(reloaded.attribution, actual.attribution);
  assert.equal(await page.getByText('modificata, non salvata', { exact: true }).count(), 0);
  await checkFactorScenarios({ page, api, out, model, analysis: reloaded });

  await openFactorConfig(page);
  await panel.getByLabel('Riferimento monetario', { exact: true }).selectOption({ label: 'E2E monetario EUR' });
  const excess = await calculate();
  await page.getByRole('button', { name: "Altre azioni sull'analisi fattoriale", exact: true }).click();
  assert(await page.getByRole('menuitem', { name: /^Esporta gli scenari/ }).isDisabled(), 'Scenari di un calcolo superato ancora esportabili');
  await page.keyboard.press('Escape');
  assert.equal(excess.attribution.risk.return_basis, 'excess_returns');
  assert(excess.attribution.returns.periods.every(p => 'risk_free' in p.contributions));
  await nav.getByRole('button', { name: 'Contributi', exact: true }).click();
  const monetaryPanel = page.getByRole('region', { name: 'Contributi', exact: true });
  await monetaryPanel.getByText('Covarianze e riconciliazione', { exact: true }).click();
  assert((await monetaryPanel.innerText()).includes('Il rischio sopra riguarda i rendimenti in eccesso'));
  await monetaryPanel.screenshot({ path: join(out, 'attribution-monetary.png') });

  await openFactorConfig(page);
  await pick(panel, 'Tipo di modello', 'Azioni · French');
  const currency = panel.getByRole('group', { name: 'Valuta di analisi', exact: true });
  assert.equal(await currency.getByRole('button', { name: 'USD', exact: true }).getAttribute('aria-pressed'), 'true');
  assert(await currency.getByRole('button', { name: 'EUR', exact: true }).isDisabled());
  await calculate(400); // La fixture offline non ha cambi USD storici: errore esplicito.
  await page.getByRole('alert').first().waitFor();
  // Il download dei cambi USD si chiede a mano, anche per strumenti in euro. Nessun download vero nell'E2E.
  let fxCalls = 0;
  await page.route('**/api/fx/rates/refresh', async route => {
    assert.deepEqual(route.request().postDataJSON(), { currencies: ['USD'] });
    fxCalls++;
    await route.fulfill({ json: { base_currency: 'EUR', results: [{ currency: 'USD', status: fxCalls === 1 ? 'error' : 'unchanged', message: fxCalls === 1 ? 'Cambio di prova non disponibile.' : 'Cache di prova invariata.' }] } });
  });
  await openFactorConfig(page);
  await panel.getByRole('button', { name: 'Aggiorna cambi USD/EUR', exact: true }).click();
  await panel.getByRole('alert').filter({ hasText: 'Cambio di prova non disponibile.' }).waitFor();
  await panel.getByRole('button', { name: 'Aggiorna cambi USD/EUR', exact: true }).click();
  await panel.getByRole('status').filter({ hasText: 'Cache di prova invariata.' }).waitFor();
  assert.equal(fxCalls, 2);
  for (const width of widths([1440, 320])) {
    await page.setViewportSize({ width, height: 1000 });
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    assert.equal(await panel.getByRole('switch', { name: 'Includi momentum (WML)' }).getAttribute('aria-checked'), 'true');
    await panel.screenshot({ path: join(out, `factor-usd-refresh-${width}.png`) });
  }
  await page.unroute('**/api/fx/rates/refresh');
  await panel.getByRole('button', { name: 'Annulla', exact: true }).click();
  await page.setViewportSize({ width: 1440, height: 1000 });
  await checkFactorViewLinks({ page, base, portfolioId: portfolio.id, benchmarkId: assets[1].id, calculate });
  console.log('Multifattoriale E2E OK: pannello con controllo della storia, fattori, confronto, storico/composizione/modello, configurazioni salvate e riaperte, risultati superati spenti, export, contributi riconciliati con e senza RF, French e cambi.');
}
