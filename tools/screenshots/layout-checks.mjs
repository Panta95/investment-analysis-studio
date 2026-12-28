import assert from 'node:assert/strict';
import { join } from 'node:path';
import { writeFileSync } from 'node:fs';
import { addToComparison, DARK, themes, widths } from './coverage.mjs';

export async function checkLayouts({ page, context, base, out, card, portfolio }) {
  const report = [];
  async function fits(name) {
    const dimensions = await page.evaluate(() => ({ width: innerWidth, scroll: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight }));
    report.push({ name, ...dimensions });
    assert(dimensions.scroll <= dimensions.width, `${name}: overflow ${JSON.stringify(dimensions)}`);
  }
  async function capture(name) {
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    await fits(name);
    await page.screenshot({ path: join(out, `layout-${name}.png`), fullPage: true });
  }
  for (const width of widths([1440, 480, 375, 320])) {
    await page.setViewportSize({ width, height: 900 });
    for (const dark of themes([false, true])) {
      await page.emulateMedia({ colorScheme: dark ? 'dark' : 'light' });
      await page.goto(`${base}/wealth`);
      await page.getByRole('heading', { name: 'Composizione degli investimenti', exact: true }).waitFor();
      await page.waitForLoadState('networkidle');
      await capture(`wealth-${width}-${dark ? 'dark' : 'light'}`);
      await page.locator('[data-testid="wealth-composition"] > summary').click();
      await fits(`wealth-expanded-${width}-${dark}`);
      const risk = page.locator('.risk-details > summary');
      await risk.click();
      await fits(`wealth-risk-${width}-${dark}`);
    }
    await page.emulateMedia({ colorScheme: 'light' });
    await page.goto(`${base}/analysis`);
    await page.locator('.cmp-empty').waitFor();
    assert.equal(await page.locator('.cmp-body .svg-chart').count(), 0, 'Grafici vuoti renderizzati prima del confronto');
    await capture(`analysis-empty-${width}`);
    await page.goto(`${base}/instruments/${card.id}`);
    const sections = page.getByRole('navigation', { name: 'Sezioni dello strumento' });
    await sections.waitFor();
    assert.equal(await page.getByRole('button', { name: 'Salva anagrafica', exact: true }).count(), 0, 'Editor aperto durante la consultazione');
    await page.waitForLoadState('networkidle');
    await capture(`instrument-overview-${width}`);
    await sections.getByRole('button', { name: 'Composizione', exact: true }).click();
    await page.getByRole('heading', { name: 'Aggiornamenti della composizione' }).waitFor();
    await fits(`instrument-composition-${width}`);
    await sections.getByRole('button', { name: /^Prezzi/ }).click();
    await page.getByRole('heading', { name: 'Fonti dei prezzi' }).waitFor();
    await fits(`instrument-prices-${width}`);
    await sections.getByRole('button', { name: 'Anagrafica', exact: true }).click();
    await page.getByRole('button', { name: 'Modifica', exact: true }).waitFor();
    await fits(`instrument-details-${width}`);
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.reload();
  // L'anagrafica è una linguetta: si legge da ?view=details, che il reload conserva.
  // Si modifica nel pannello laterale; Annulla scarta la bozza.
  const editPanel = page.locator('dialog.side-panel');
  await page.getByRole('button', { name: 'Modifica', exact: true }).click();
  const ter = editPanel.getByLabel('TER (% annuo)', { exact: true });
  const expected = card.expense_ratio == null ? '' : String(Number((card.expense_ratio * 100).toPrecision(12)));
  assert.equal(await ter.inputValue(), expected);
  await ter.fill('0.25');
  await editPanel.getByRole('button', { name: 'Annulla', exact: true }).click();
  await editPanel.waitFor({ state: 'detached' });
  await page.getByRole('button', { name: 'Modifica', exact: true }).click();
  assert.equal(await ter.inputValue(), expected, 'Annulla non ripristina il TER');
  const saved = page.waitForResponse(r => r.url().endsWith(`/cards/${card.id}`) && r.request().method() === 'PATCH');
  await editPanel.getByRole('button', { name: 'Salva anagrafica', exact: true }).click();
  const savedResponse = await saved;
  assert(savedResponse.ok(), await savedResponse.text());
  assert.equal((await savedResponse.json()).expense_ratio, card.expense_ratio, 'TER cambiato nel round-trip');
  await editPanel.waitFor({ state: 'detached' });

  await page.getByRole('link', { name: 'Aggiungi ad analisi' }).click();
  await page.locator('.sel-chip').first().waitFor();
  assert.equal(await page.locator('.sel-chip').count(), 1);
  const calculation = page.waitForResponse(r => r.url().endsWith('/analysis/compare'));
  await page.getByRole('button', { name: 'Calcola', exact: true }).click();
  assert((await calculation).ok(), 'Confronto dalla scheda fallito');
  await page.getByRole('heading', { name: 'Andamento in base 100', exact: true }).waitFor();
  const results = page.getByRole('navigation', { name: 'Risultati del confronto' });
  for (const width of widths([1440, 375, 320])) {
    await page.setViewportSize({ width, height: 900 });
    for (const name of ['Rendimenti', 'Rischio', 'Composizione']) {
      await results.getByRole('button', { name, exact: true }).click();
      await page.getByRole('heading', { name: name === 'Rendimenti' ? 'Misure del periodo' : name === 'Rischio' ? 'Cadute più profonde' : 'Sovrapposizione degli ETF', exact: true }).waitFor();
      await capture(`analysis-${name}-${width}`);
    }
  }
  // Cambiare vista aggiorna l'indirizzo; si torna indietro con la cronologia.
  await results.getByRole('button', { name: 'Rischio', exact: true }).click();
  assert(new URL(page.url()).searchParams.get('result') === 'risk');
  await results.getByRole('button', { name: 'Rendimenti', exact: true }).click();
  // Una voce si nasconde dalla legenda del grafico e resta nascosta nelle altre schede.
  const legend = page.locator('.series-keys').first();
  assert.equal(await legend.getByRole('button').first().getAttribute('aria-pressed'), 'true');

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.getByRole('group', { name: 'Periodo', exact: true }).getByRole('button', { name: '1 anno', exact: true }).click();
  await page.getByText(/Hai cambiato la selezione o il periodo/).waitFor();
  assert.equal(await page.locator('.cmp-body.is-stale').count(), 1, 'Risultati di prima non spenti');
  const recalc = page.waitForResponse(r => r.url().endsWith('/analysis/compare'));
  await page.getByRole('region', { name: 'Selezione del confronto' }).getByRole('button', { name: 'Calcola', exact: true }).click();
  assert((await recalc).ok());
  await page.locator('.cmp-body.is-stale').waitFor({ state: 'detached' });

  // Modello, salvataggio e riapertura dal titolo.
  await page.setViewportSize({ width: 1440, height: 1000 });
  const models = (await (await context.request.get(`${base}/api/portfolios`)).json()).results;
  const model = models.find(item => item.kind !== 'real');
  assert(model, 'Fixture senza modello');
  await addToComparison(page, model.name);
  const modelCalculation = page.waitForResponse(r => r.url().endsWith('/analysis/compare'));
  await page.getByRole('region', { name: 'Selezione del confronto' }).getByRole('button', { name: 'Calcola', exact: true }).click();
  const compared = await modelCalculation;
  assert(compared.ok(), await compared.text());
  const comparedBody = await compared.json();
  const composite = comparedBody.instruments.find(item => item.provider === 'composite');
  assert(composite, 'Modello escluso dal confronto');
  assert(composite.contributions?.length > 0, 'Contributi del modello assenti senza le posizioni');
  await results.getByRole('button', { name: 'Composizione', exact: true }).click();
  await page.getByRole('heading', { name: 'Da dove viene il risultato', exact: true }).waitFor();
  await page.locator('.cmp-contrib .contrib-total').waitFor();
  if (DARK) {
    await page.emulateMedia({ colorScheme: 'dark' });
    await capture('analysis-model-dark');
    await page.emulateMedia({ colorScheme: 'light' });
  }
  await page.getByRole('button', { name: 'Salva', exact: true }).click();
  const savePanel = page.locator('dialog.side-panel');
  await savePanel.getByLabel("Nome dell'analisi").fill('E2E layout');
  const saving = page.waitForResponse(r => r.url().endsWith('/watchlists') && r.request().method() === 'POST');
  await savePanel.getByRole('button', { name: 'Salva analisi', exact: true }).click();
  assert((await saving).ok());
  await savePanel.waitFor({ state: 'detached' });
  await page.getByRole('heading', { name: /E2E layout/ }).waitFor();
  // Nuova analisi svuota la selezione; il menu del titolo riapre quella salvata.
  await page.getByRole('button', { name: 'E2E layout: altre analisi salvate', exact: true }).click();
  await page.getByRole('menuitem', { name: /^Nuova analisi/ }).click();
  await page.locator('.cmp-empty').waitFor();
  assert.equal(await page.locator('.sel-chip').count(), 0);
  await page.getByRole('button', { name: 'Nuova analisi: altre analisi salvate', exact: true }).click();
  await page.getByRole('menuitem', { name: /^E2E layout/ }).click();
  await page.locator('.sel-chip').filter({ hasText: model.name }).waitFor();
  assert.equal(await page.locator('.sel-chip').count(), 2);

  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto(`${base}/instruments/${card.id}`);
  await page.getByRole('button', { name: 'Registra operazione', exact: true }).click();
  await page.getByRole('menuitem', { name: new RegExp(`^${portfolio.name}`) }).click();
  await page.getByRole('button', { name: 'Registra operazione', exact: true }).waitFor();
  assert.equal(await page.getByRole('combobox', { name: 'Strumento', exact: true }).inputValue(), card.name);
  // Both the shared refresh hook and the per-instrument action release a pending
  // stream when React unmounts the page. No provider request leaves the browser.
  for (const single of [false, true]) {
    await page.goto(single ? `${base}/analysis?card=${card.id}` : `${base}/wealth`);
    if (single) {
      await page.locator('.sel-chip').first().waitFor();
      await page.locator('.sel-chip').first().getByRole('button', { name: /^Azioni su / }).click();
      await page.getByRole('menuitem', { name: 'Copertura e aggiornamento', exact: true }).click();
      await page.locator('dialog.side-panel').waitFor();
    }
    await page.evaluate(() => {
      const original = window.fetch;
      window.__refreshProbe = { original, started: false, cancelled: false };
      window.fetch = async (...args) => {
        if (String(args[0]).endsWith('/api/refresh')) {
          window.__refreshProbe.started = true;
          return new Response(new ReadableStream({
            start(controller) { controller.enqueue(new TextEncoder().encode('{"event":"start","total":1,"labels":["Prova annullamento"]}\n')); },
            cancel() { window.__refreshProbe.cancelled = true; }
          }), { headers: { 'Content-Type': 'application/x-ndjson' } });
        }
        return original(...args);
      };
    });
    try {
      const action = single ? page.locator('dialog.side-panel').getByRole('button', { name: /^Aggiorna i prezzi di / }).first() : page.getByRole('button', { name: 'Aggiorna prezzi', exact: true });
      await action.click();
      await page.waitForFunction(() => window.__refreshProbe.started);
      // Il pannello si chiude: l'aggiornamento continua finché la pagina c'è.
      if (single) { await page.keyboard.press('Escape'); await page.locator('dialog.side-panel').waitFor({ state: 'detached' }); }
      await page.getByRole('link', { name: 'Strumenti', exact: true }).click();
      await page.waitForFunction(() => window.__refreshProbe.cancelled);
    } finally {
      await page.evaluate(() => { window.fetch = window.__refreshProbe.original; delete window.__refreshProbe; });
    }
  }
  writeFileSync(join(out, 'layout-measurements.json'), JSON.stringify(report, null, 2));
  console.log('Layout OK: patrimonio anche espanso, 4 viste strumento, TER, selezione e 3 risultati analisi, precompilazione operazione.');
}
