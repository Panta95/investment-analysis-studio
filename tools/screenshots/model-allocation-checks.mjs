import assert from 'node:assert/strict';
import { join } from 'node:path';
import { themes, widths, chooseTheme } from './coverage.mjs';

export async function checkModelAllocation({ page, api, base, out }) {
  const cards = (await api('GET', '/cards?limit=200')).results.filter(c => c.status !== 'archived' && c.instrument_type === 'etf');
  assert(cards.length >= 2);
  const ids = [];
  const editor = () => page.locator('.model-instruments');
  const toggle = (name) => page.getByRole('switch', { name: `Includi ${name} nel modello`, exact: true });
  const tab = (name) => page.getByRole('navigation', { name: 'Viste del modello' }).getByRole('button', { name, exact: true }).click();
  const order = (group, label) => page.getByRole('group', { name: group, exact: true }).getByRole('button', { name: label, exact: true }).click();
  async function drag(source, target) {
    // La card "Come sarebbe andato" si carica dopo la pagina e, quando arriva,
    // spinge in basso la tabella: premendo prima, il mouse scende dove la maniglia
    // era e il trascinamento non parte. Si aspetta che abbia finito.
    await page.locator('.model-backtest').getByText('Ricostruzione in corso…', { exact: true }).waitFor({ state: 'detached' });
    // Start the native drag before scrolling a tall category to its destination.
    await source.scrollIntoViewIfNeeded();
    // hover() aspetta che la maniglia sia ferma e ci porta il mouse al centro.
    await source.hover();
    const from = await source.boundingBox();
    await page.mouse.down();
    await page.mouse.move(from.x + from.width / 2 + 10, from.y + from.height / 2 + 10, { steps: 5 });
    await target.scrollIntoViewIfNeeded();
    const to = await target.boundingBox();
    await page.mouse.move(to.x + to.width / 2, to.y + to.height / 2, { steps: 5 });
    await page.mouse.move(to.x + to.width / 2, to.y + to.height / 2 + 1);
    await page.mouse.up();
  }
  async function save() {
    // Senza modifiche la barra non c'è: il modello salvato è già quello sullo schermo.
    const bar = page.getByRole('region', { name: 'Modifiche non salvate' });
    if (!await bar.isVisible()) return api('GET', `/portfolios/${new URL(page.url()).pathname.split('/').pop()}`);
    const waiting = page.waitForResponse(r => r.request().method() === 'PATCH' && /\/api\/portfolios\/[^/]+$/.test(r.url()));
    // La bozza di tutte le schede si salva dalla barra in basso.
    await page.getByRole('region', { name: 'Modifiche non salvate' }).getByRole('button', { name: 'Salva modello', exact: true }).click();
    const response = await waiting;
    assert(response.ok(), await response.text());
    await page.getByText('Modello salvato.', { exact: true }).waitFor();
    return response.json();
  }
  async function create(mode, name) {
    await page.goto(`${base}/models`);
    // "Nuovo" è un menu: il portafoglio modello si crea nel pannello laterale.
    await page.getByRole('button', { name: 'Nuovo', exact: true }).click();
    await page.getByRole('menuitem', { name: 'Portafoglio modello', exact: true }).click();
    const form = page.locator('dialog.side-panel form');
    await form.getByLabel('Nome', { exact: true }).fill(name);
    await form.getByRole('group', { name: 'Costruzione' }).getByRole('button', { name: mode === 'categories' ? 'Per categorie' : 'Per strumenti', exact: true }).click();
    if (mode === 'instruments') await form.getByRole('group', { name: 'Pesi' }).getByRole('button', { name: 'Percentuali', exact: true }).click();
    const waiting = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/api/portfolios'));
    await form.getByRole('button', { name: 'Crea modello', exact: true }).click();
    const response = await waiting;
    assert(response.ok(), await response.text());
    const model = await response.json(); ids.push(model.id);
    await page.waitForURL(`${base}/models/${model.id}`);
    await page.getByRole('navigation', { name: 'Viste del modello' }).waitFor();
    return model;
  }
  async function addCategory(name, weight) {
    // Le categorie sono quelle del catalogo: si scelgono, non si scrivono.
    await page.getByLabel('Aggiungi categoria', { exact: true }).selectOption({ label: name });
    await page.getByLabel(`Peso ${name} (%)`, { exact: true }).fill(weight);
  }
  async function addInstrument(group, card, weight) {
    await page.getByRole('button', { name: `Strumento o indice in ${group}`, exact: true }).click();
    const picker = page.getByRole('combobox', { name: `Aggiungi strumento o indice · ${group}`, exact: true });
    await picker.fill(card.name);
    await picker.press('ArrowDown'); await picker.press('Enter');
    await page.getByLabel(`Peso relativo · ${card.name} (%)`, { exact: true }).fill(weight);
  }
  async function capture(name) {
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    if (!await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)) {
      await page.screenshot({path:join(out, 'model-allocation-overflow.png'), fullPage:true});
      assert.fail(`${name}: overflow pagina`);
    }
    await editor().screenshot({ path: join(out, `model-allocation-${name}.png`) });
  }
  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    const model = await create('categories', 'E2E · Modello per categorie');
    await addCategory('Azionario', '60');
    await addCategory('Obbligazionario', '40');
    await addInstrument('Azionario', cards[0], '100');
    await addInstrument('Obbligazionario', cards[1], '100');
    let saved = await save();
    assert(saved.allocation_complete);
    assert.equal(saved.positions.find(p => p.card_id === cards[0].id).weight_pct, 60);
    assert.deepEqual(saved.categories.map(c => c.id), ['equity', 'bonds']);
    // A disabled category leaves the others in proportion, and comes back as it was.
    const bonds = toggle('Obbligazionario');
    await bonds.click();
    await page.locator('tr[data-category-id="bonds"]').getByText('esclusa: le altre si riportano a 100').waitFor();
    await page.locator('tr[data-category-id="equity"]').getByText('100,0%', { exact: true }).waitFor();
    saved = await save();
    assert(saved.allocation_complete);
    assert.equal(saved.categories.find(c => c.id === 'bonds').enabled, false);
    assert.equal(saved.positions.find(p => p.card_id === cards[0].id).weight_pct, 100);
    await bonds.click();
    saved = await save();
    assert.equal(saved.positions.find(p => p.card_id === cards[0].id).weight_pct, 60);
    // Keyboard reorder, weight view, and restoration of manual order.
    await page.getByRole('button', { name: 'Sposta su Obbligazionario', exact: true }).focus();
    await page.keyboard.press('Enter');
    const roots = () => page.locator('.tree-table tr.tree-category td:nth-child(3) > b');
    assert.deepEqual(await roots().allTextContents(), ['Obbligazionario', 'Azionario']);
    await order('Ordine di categorie e strumenti', 'Per peso');
    assert.deepEqual(await roots().allTextContents(), ['Azionario', 'Obbligazionario']);
    await order('Ordine di categorie e strumenti', 'Il mio');
    assert.deepEqual(await roots().allTextContents(), ['Obbligazionario', 'Azionario']);
    // Actual browser drag/drop on the handle, confined to sibling groups.
    const rootNodes = page.locator('.tree-table tr.tree-category');
    await drag(rootNodes.first().locator('.model-drag-handle').first(), rootNodes.last().locator('td').nth(2));
    assert.deepEqual(await roots().allTextContents(), ['Azionario', 'Obbligazionario']);
    await save(); await page.reload();
    await roots().first().waitFor();
    assert.deepEqual(await roots().allTextContents(), ['Azionario', 'Obbligazionario']);
    // Move the second instrument to Azionario with an absolute weight, and leave
    // the empty category at zero: 30% of the portfolio is 30% of Azionario.
    const equity = saved.categories.find(c => c.name === 'Azionario');
    await page.getByRole('button', { name: `Azioni · ${cards[1].name}`, exact: true }).click();
    await page.getByRole('menuitem', { name: `Sposta in ${equity.name}`, exact: true }).click();
    await page.getByLabel('Peso Obbligazionario (%)', { exact: true }).fill('0');
    await page.getByLabel(`Peso relativo · ${cards[0].name} (%)`, { exact: true }).fill('60');
    await page.getByRole('group', { name: `Tipo di peso · ${cards[1].name}`, exact: true }).getByRole('button', { name: 'Assoluto', exact: true }).click();
    await page.getByLabel(`Peso assoluto · ${cards[1].name} (%)`, { exact: true }).fill('30');
    // 60 relativo e 30 assoluto (su una categoria al 100 %) si riportano a 100: 66,7 e 33,3.
    await page.locator(`tr[data-card-id="${cards[0].id}"]`).getByText('66,7%', { exact: true }).waitFor();
    const memberIds = () => page.locator('.tree-table tr.tree-member').evaluateAll(nodes => nodes.map(n => n.dataset.cardId));
    await page.getByRole('button', { name: `Sposta su ${cards[1].name}`, exact: true }).click();
    assert.deepEqual(await memberIds(), [cards[1].id, cards[0].id]);
    await order('Ordine di categorie e strumenti', 'Per peso');
    assert.deepEqual(await memberIds(), [cards[0].id, cards[1].id]);
    await order('Ordine di categorie e strumenti', 'Il mio');
    assert.deepEqual(await memberIds(), [cards[1].id, cards[0].id]);
    const members = page.locator('.tree-table tr.tree-member');
    await drag(members.first().locator('.model-drag-handle'), members.last());
    assert.deepEqual(await memberIds(), [cards[0].id, cards[1].id]);
    // The target amount (in Impostazioni, same draft) shows each weight in euro.
    await tab('Impostazioni');
    await page.getByLabel('Cifra target (€)', { exact: true }).fill('10000');
    saved = await save();
    await tab('Allocazione');
    assert(Math.abs(saved.positions.find(p => p.card_id === cards[0].id).weight_pct - 200 / 3) < 1e-9);
    assert.equal(saved.positions.find(p => p.card_id === cards[1].id).absolute_weight_pct, 30);
    assert.equal(saved.positions.find(p => p.card_id === cards[1].id).relative_weight_pct, null);
    assert.equal(saved.target_amount, 10000);
    await page.reload(); await roots().first().waitFor();
    await page.getByText(/6\.?666,67\s€/).first().waitFor();
    // Composition tab: the look inside the funds, as for a real portfolio.
    await tab('Composizione');
    await page.getByRole('heading', { name: 'Classe di attivo', exact: true }).waitFor();
    await page.screenshot({ path: join(out, 'model-composition.png'), fullPage: true });
    await tab('Allocazione');
    for (const theme of themes(['light', 'dark'])) {
      await page.setViewportSize({ width: 1440, height: 1000 });
      await chooseTheme(page, theme === 'light' ? 'Chiaro' : 'Scuro');
      for (const width of widths([1440, 480, 375, 320])) {
        await page.setViewportSize({ width, height: 1000 });
        await capture(`categories-${width}-${theme}`);
      }
    }
    await page.setViewportSize({ width: 1440, height: 1000 });
    await toggle(cards[0].name).click();
    await toggle(cards[1].name).click();
    saved = await save();
    assert.equal(saved.allocation_complete, false);
    assert.match(saved.allocation_issues.join(' '), /Azionario/);
    await page.getByText('Modello incompleto: puoi salvarlo e completarlo dopo.').waitFor();
    await capture('incomplete');
    // Both construction modes use the same model creation flow.
    const flat = await create('instruments', 'E2E · Modello per strumenti');
    for (const card of cards.slice(0, 2)) {
      const picker = page.getByRole('combobox', { name: 'Aggiungi strumento o indice', exact: true });
      await picker.fill(card.name); await picker.press('ArrowDown'); await picker.press('Enter');
      await page.getByRole('button', { name: 'Aggiungi', exact: true }).click();
    }
    const rows = editor().locator('tbody tr[data-card-id]');
    await page.getByLabel(`Peso ${cards[0].name} (%)`, { exact: true }).fill('60');
    await page.getByLabel(`Peso ${cards[1].name} (%)`, { exact: true }).fill('40');
    await page.getByRole('button', { name: `Sposta su ${cards[1].name}`, exact: true }).click();
    await save(); await page.reload();
    await editor().locator('tbody tr[data-card-id]').first().waitFor();
    assert.equal(await rows.first().getAttribute('data-card-id'), cards[1].id);
    await order('Ordine degli strumenti', 'Per peso');
    assert.equal(await rows.first().getAttribute('data-card-id'), cards[0].id);
    await order('Ordine degli strumenti', 'Il mio');
    assert.equal(await rows.first().getAttribute('data-card-id'), cards[1].id);
    await drag(rows.first().locator('.model-drag-handle'), rows.last());
    assert.equal(await rows.first().getAttribute('data-card-id'), cards[0].id);
    await save();
    for (const width of widths([1440, 480, 375, 320])) {
      await page.setViewportSize({ width, height: 1000 }); await capture(`instruments-${width}`);
    }
    assert.equal((await api('GET', `/portfolios/${flat.id}`)).construction_mode, 'instruments');
    assert.equal((await api('GET', `/portfolios/${model.id}`)).categories.find(c => c.id === equity.id).name, 'Azionario');
  } finally {
    await page.setViewportSize({ width: 1440, height: 1000 });
    for (const id of ids) await api('DELETE', `/portfolios/${id}`);
  }
}
