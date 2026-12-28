import assert from 'node:assert/strict';
import { join } from 'node:path';
import { writeFileSync } from 'node:fs';
import { themes, widths } from './coverage.mjs';

export async function checkPortfolioCategories({ page, context, api, base, out }) {
  const portfolios = (await api('GET', '/portfolios?kind=real')).results;
  const portfolio = portfolios.find(p => p.position_count > 0);
  assert(portfolio, 'Fixture senza portafoglio reale popolato');
  const path = `/portfolios/${portfolio.id}/organization`;
  const original = await api('GET', path);
  const performance = await api('GET', `/portfolios/${portfolio.id}/performance`);
  assert(performance.positions.length >= 2);
  const [first, second] = performance.positions;
  const url = `${base}/portfolios/real/${portfolio.id}`;
  let model;
  const measurements = [];
  const title = label => page.locator('details.compact-panel > summary').filter({ has: page.locator('strong', { hasText: label }) });
  async function capture(name) {
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const dimensions = await page.evaluate(() => ({ width: innerWidth, scroll: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight,
      regions: [...document.querySelectorAll('.panel-scroll')].filter(e => e.getBoundingClientRect().height > 0).map(e => ({ height: e.getBoundingClientRect().height, content: e.scrollHeight, label: e.getAttribute('aria-label') })) }));
    assert(dimensions.scroll <= dimensions.width, `${name}: overflow della pagina`);
    assert(dimensions.regions.every(r => r.height <= Math.min(460, 900 * .6) + 2), `${name}: elenco senza limite verticale`);
    measurements.push({ name, ...dimensions });
    await page.screenshot({ path: join(out, `categories-${name}.png`), fullPage: true });
  }
  try {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(url);
    await page.getByRole('button', { name: 'Organizza categorie', exact: true }).click();
    await page.getByLabel(`Categoria di ${first.card_name}`, { exact: true }).selectOption('equity');
    await page.getByLabel(`Categoria di ${second.card_name}`, { exact: true }).selectOption('tactical');
    // Changing the weight view must retain an unsaved selection.
    await page.getByRole('button', { name: 'Nella categoria', exact: true }).click();
    await page.getByRole('button', { name: 'Sul portafoglio', exact: true }).click();
    assert.equal(await page.getByLabel(`Categoria di ${first.card_name}`, { exact: true }).inputValue(), 'equity');
    await page.getByRole('button', { name: 'Salva categorie', exact: true }).click();
    await page.getByRole('status').filter({ hasText: 'Organizzazione salvata' }).waitFor();
    await page.reload(); await page.getByRole('button', { name: 'Organizza categorie', exact: true }).waitFor();
    const saved = await api('GET', path);
    assert.equal(saved.assignments[first.card_id], 'equity');
    assert.equal(saved.assignments[second.card_id], 'tactical');
    const groupRow = label => page.locator('.positions-table tr.group-row').filter({ hasText: label });
    await groupRow('Tattico').waitFor();
    await page.getByLabel('Ordina strumenti', { exact: true }).selectOption('asc');
    await page.getByRole('status').filter({ hasText: 'Organizzazione salvata' }).waitFor();
    assert.equal((await api('GET', path)).position_sort, 'asc');
    await page.getByRole('button', { name: 'Organizza categorie', exact: true }).click();
    await title('Ordine delle categorie').click();
    await page.getByRole('button', { name: 'Sposta su Obbligazionario', exact: true }).click();
    await page.getByRole('button', { name: 'Salva categorie', exact: true }).click();
    await page.getByRole('status').filter({ hasText: 'Organizzazione salvata' }).waitFor();
    const ordered = await api('GET', path);
    assert.equal(ordered.group_order[0], 'bonds');
    // The personal order puts Obbligazionario first in the single positions table.
    await page.reload();
    await page.getByRole('button', { name: 'Organizza categorie', exact: true }).waitFor();
    if (await groupRow('Obbligazionario').count()) assert.match(await page.locator('.positions-table tr.group-row').first().innerText(), /^Obbligazionario/);
    // Conflict keeps the draft; the explicit discard action reloads latest data.
    await page.getByRole('button', { name: 'Organizza categorie', exact: true }).click();
    await page.getByLabel(`Categoria di ${first.card_name}`, { exact: true }).selectOption('cash');
    const concurrent = await api('GET', path);
    await api('PATCH', path, { ...concurrent, expected_revision: concurrent.revision, position_sort: 'name' });
    await page.getByRole('button', { name: 'Salva categorie', exact: true }).click();
    await page.getByRole('button', { name: 'Scarta bozza e ricarica valori salvati' }).waitFor();
    assert.equal(await page.getByLabel(`Categoria di ${first.card_name}`, { exact: true }).inputValue(), 'cash');
    await page.getByRole('button', { name: 'Scarta bozza e ricarica valori salvati' }).click();
    await page.waitForFunction(() => !document.querySelector('.organization-editor .error-banner'));
    assert.equal(await page.getByLabel(`Categoria di ${first.card_name}`, { exact: true }).inputValue(), 'equity');
    await page.getByRole('button', { name: 'Annulla modifiche', exact: true }).click();
    model = await api('POST', '/portfolios', { name: 'Categorie E2E', kind: 'benchmark', allocation_mode: 'weight', positions: [{ card_id: first.card_id, weight_pct: 60 }, { card_id: second.card_id, weight_pct: 40, enabled: false }] });
    const modelPath = `/portfolios/${model.id}/organization`;
    const modelOrg = await api('GET', modelPath);
    await api('PATCH', modelPath, { ...modelOrg, expected_revision: 0, assignments: { [first.card_id]: 'bonds', [second.card_id]: 'cash' } });
    // Nel modello la categoria di uno strumento è la tendina della sua riga;
    // la seconda posizione è spenta, quindi Obbligazionario è tutto il modello.
    await page.goto(`${base}/models/${model.id}`);
    await page.locator('.model-instruments').waitFor();
    assert.equal(await page.getByLabel(`Categoria di ${first.card_name}`, { exact: true }).inputValue(), 'bonds');
    await page.locator('.model-weights .legend').getByText(/Obbligazionario\s*100%/).waitFor();
    assert.equal((await api('GET', path)).assignments[first.card_id], 'equity');
    const modelComposition = await api('GET', `/portfolios/${model.id}/composition`);
    const diagnostic = page.getByRole('button', { name: 'Nascondi collegamento diagnostica' });
    if (await diagnostic.isVisible()) await diagnostic.click();
    // Read-only stress responses use real fixture values and 120 distinct identities.
    const categories = ['equity', 'bonds', 'certificates', 'diversifiers', 'commodities', 'tactical', 'cash'];
    const stress = Array.from({ length: 120 }, (_, i) => ({ ...first, card_id: `stress-${i}`, card_name: `Strumento ${String(i).padStart(3, '0')} · denominazione estesa per verifica interfaccia`, market_value: 1000 + i, warnings: [] }));
    const stressOrg = { ...saved, assignments: Object.fromEntries(stress.map((p, i) => [p.card_id, categories[Math.floor(i / 20)]])), position_sort: 'desc' };
    const perfPattern = `**/api/portfolios/${portfolio.id}/performance`;
    const orgPattern = `**/api/portfolios/${portfolio.id}/organization`;
    await page.route(perfPattern, route => route.fulfill({ json: { ...performance, positions: stress, totals: { ...performance.totals, market_value: stress.reduce((n, p) => n + p.market_value, 0) } } }));
    await page.route(orgPattern, route => route.fulfill({ json: stressOrg }));
    const timing = await api('GET', `/cards/${first.card_id}/trade-history?portfolio_id=${portfolio.id}`);
    await page.route('**/api/cards/stress-*/trade-history?*', route => route.fulfill({ json: timing }));
    const transactions = await api('GET', `/portfolios/${portfolio.id}/transactions`);
    const txPattern = `**/api/portfolios/${portfolio.id}/transactions`;
    await page.route(txPattern, route => route.fulfill({ json: { ...transactions, total: 150, results: Array.from({ length: 150 }, (_, i) => ({ ...transactions.results[0], id: `stress-tx-${i}` })) } }));
    const modelCompPattern = `**/api/portfolios/${model.id}/composition?*`;
    const modelOrgPattern = `**/api/portfolios/${model.id}/organization`;
    await page.route(modelCompPattern, route => route.fulfill({ json: { ...modelComposition, positions: stress.map(p => ({ ...modelComposition.positions[0], card_id: p.card_id, card_name: p.card_name, weight_pct: 100/120, input_weight_pct: 100/120, warnings: [] })) } }));
    await page.route(modelOrgPattern, route => route.fulfill({ json: { ...stressOrg, portfolio_id: model.id } }));
    for (const width of widths([1440, 480, 375, 320])) {
      await page.setViewportSize({ width, height: 900 });
      for (const theme of themes(['light', 'dark'])) {
        await page.emulateMedia({ colorScheme: theme });
        await page.goto(url); await page.getByRole('button', { name: 'Organizza categorie', exact: true }).waitFor();
        await capture(`positions-${width}-${theme}`);
        assert.equal(await page.locator('.positions-table tr.position-row').count(), 120, 'Stress: tutte le posizioni in una tabella');
        await page.getByRole('button', { name: 'Operazioni', exact: true }).click();
        await page.locator('section.ledger-card').waitFor();
        await capture(`transactions-${width}-${theme}`);
        await page.getByRole('button', { name: 'Composizione', exact: true }).click();
        await page.getByRole('heading', { name: 'Società', exact: true }).waitFor();
        await capture(`allocation-${width}-${theme}`);
        const more = page.getByRole('button', { name: /^Mostra altre \d+ società$/ });
        if (await more.count()) { await more.click(); await capture(`allocation-expanded-${width}-${theme}`); }
        await page.goto(`${base}/models/${model.id}`);
        await page.locator('.model-instruments tbody tr[data-card-id]').first().waitFor();
        await capture(`model-${width}-${theme}`);
      }
    }
    await page.unroute(perfPattern); await page.unroute(orgPattern); await page.unroute(txPattern);
    writeFileSync(join(out, 'categories-measurements.json'), JSON.stringify(measurements, null, 2));
  } finally {
    await page.unrouteAll({ behavior: 'wait' });
    const current = await api('GET', path);
    await api('PATCH', path, { ...original, expected_revision: current.revision });
    if (model) await api('DELETE', `/portfolios/${model.id}`);
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.emulateMedia({ colorScheme: 'light' });
  }
  console.log('E2E categorie: assegnazioni, isolamento, conflitto, memoria pannelli, 120 posizioni e 150 operazioni, 8 combinazioni viewport/tema.');
}
