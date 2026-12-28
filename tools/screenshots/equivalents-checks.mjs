import assert from 'node:assert/strict';
import { join } from 'node:path';

// Gruppi di strumenti equivalenti: creazione da Modelli, una riga e una fetta nel
// portafoglio reale, una riga nel confronto, la scelta del membro da comprare nel
// riallineamento. Lascia la fixture com'era.
export async function checkEquivalents({ page, api, base, out }) {
  const portfolio = (await api('GET', '/portfolios?kind=real')).results.find(p => p.position_count > 0);
  assert(portfolio, 'Fixture con portafoglio reale richiesta');
  const original = await api('GET', `/portfolios/${portfolio.id}`);
  const orgPath = `/portfolios/${portfolio.id}/organization`;
  const originalOrg = await api('GET', orgPath);
  const [first, second] = (await api('GET', `/portfolios/${portfolio.id}/performance`)).positions;
  assert(first && second, 'Servono due posizioni aperte');
  const name = 'Azionario globale E2E';
  let group;
  let model;
  async function shot(locator, file) {
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    await locator.screenshot({ path: join(out, file) });
  }
  try {
    await api('PATCH', orgPath, { ...originalOrg, expected_revision: originalOrg.revision,
      assignments: { ...originalOrg.assignments, [first.card_id]: 'equity', [second.card_id]: 'equity' } });
    await page.setViewportSize({ width: 1440, height: 1000 });

    // Il gruppo si crea dalla linguetta Strumenti equivalenti, nel pannello laterale.
    await page.goto(`${base}/models/equivalents`);
    await page.getByRole('button', { name: 'Nuovo gruppo', exact: true }).click();
    const form = page.locator('dialog.side-panel').getByRole('form', { name: 'Nuovo gruppo di strumenti equivalenti' });
    await form.getByLabel('Nome del gruppo', { exact: true }).fill(name);
    for (const position of [first, second]) {
      const picker = form.getByRole('combobox', { name: 'Aggiungi strumento', exact: true });
      await picker.fill(position.card_name);
      await picker.press('ArrowDown'); await picker.press('Enter');
      await form.getByRole('button', { name: `Togli ${position.card_name}`, exact: true }).waitFor();
    }
    // L'ordine si cambia con le frecce, e torna com'era.
    await form.getByRole('button', { name: `Sposta giù ${first.card_name}`, exact: true }).click();
    assert.match(await form.locator('.eq-order-list li').first().innerText(), new RegExp(second.card_name.replace(/[()]/g, '.')));
    await form.getByRole('button', { name: `Sposta su ${first.card_name}`, exact: true }).click();
    await shot(page.locator('dialog.side-panel'), 'equivalents-editor.png');
    await form.getByRole('button', { name: 'Salva gruppo', exact: true }).click();
    await form.waitFor({ state: 'detached' });
    group = (await api('GET', '/equivalent-groups')).find(g => g.name === name);
    assert(group, 'Gruppo non salvato');
    assert.deepEqual(group.members.map(m => m.card_id), [first.card_id, second.card_id]);
    // La card dice quanto ne possiedi e in quale portafoglio.
    const card = page.getByRole('region', { name: `Gruppo ${name}`, exact: true });
    await card.waitFor();
    assert.match(await card.innerText(), new RegExp(`in ${portfolio.name}`));
    assert.match(await card.innerText(), /In nessun obiettivo/);
    await shot(page.locator('.equivalents-page'), 'equivalents-panel.png');

    // Un target che nomina il gruppo: una riga sola nel confronto.
    model = await api('POST', '/target-models', { name: 'Target E2E equivalenti', categories: [
      { category_id: 'equity', weight_pct: 100, instruments: [{ card_id: group.id, weight_pct: 100 }] }] });
    await api('PATCH', `/portfolios/${portfolio.id}`, { target_model_id: model.id, model_portfolio_id: null });
    const comparison = await api('GET', `/portfolios/${portfolio.id}/target-comparison`);
    const row = comparison.rows.find(r => r.id === group.id);
    assert(row?.is_group, 'Il confronto non ha la riga del gruppo');
    assert.deepEqual(row.members, [first.card_name, second.card_name]);
    assert(!comparison.rows.some(r => r.id === first.card_id), 'Un membro compare da solo nel confronto');
    // La card del gruppo dice in quale obiettivo conta, e con quale peso.
    await page.goto(`${base}/models/equivalents`);
    await card.getByText(/Nell'obiettivo Target E2E equivalenti: 100 % in Azionario/).waitFor();

    // Posizioni: una riga e una fetta per il gruppo, con i membri nel dettaglio.
    await page.goto(`${base}/portfolios/real/${portfolio.id}`);
    // Una riga sola per il gruppo nella tabella delle posizioni; il dettaglio mostra i membri.
    const table = page.locator('.positions-table');
    const groupRow = table.locator(`tr[data-position="${group.id}"]`);
    await groupRow.waitFor();
    assert((await groupRow.innerText()).includes('2 strumenti equivalenti'));
    assert.equal(await table.locator(`tr[data-position="${first.card_id}"]`).count(), 0, 'Un membro ha una riga sua');
    await groupRow.click();
    const detail = table.locator('.detail-row');
    await detail.getByRole('link', { name: second.card_name }).first().waitFor();
    await shot(page.locator('.positions-card'), 'equivalents-positions.png');
    // In Pianificazione il gruppo è una riga del confronto, senza scheda da aprire.
    await page.goto(`${base}/portfolios/real/${portfolio.id}?tab=actions`);
    const planRow = page.locator('.plan-table tr').filter({ hasText: name }).first();
    await planRow.waitFor();
    assert((await planRow.textContent()).includes(`strumenti equivalenti: ${first.card_name} · ${second.card_name}`));
    assert.equal(await planRow.locator('a').count(), 0, 'Il gruppo non ha una scheda da aprire');

    // Riallineamento: si compra un membro, e la scelta rifa' il calcolo.
    await page.getByRole('button', { name: 'Tutto subito', exact: true }).click();
    await page.getByRole('button', { name: 'Solo acquisti', exact: true }).click();
    await page.getByLabel('Quanto investire', { exact: true }).fill('1000');
    const picker = page.getByLabel(`Strumento da comprare · ${name}`, { exact: true });
    await picker.waitFor();
    const proposed = await picker.inputValue();
    assert([first.card_id, second.card_id].includes(proposed));
    const other = proposed === first.card_id ? second.card_id : first.card_id;
    const chosen = page.waitForRequest(request => request.url().includes('/rebalance?') && request.url().includes(`buy_with=${other}`));
    await picker.selectOption(other);
    await chosen;
    await page.waitForFunction(id => [...document.querySelectorAll('select')].some(s => s.value === id && s.getAttribute('aria-label')?.startsWith('Strumento da comprare')), other);
    await shot(page.locator('.invest-panel'), 'equivalents-rebalance.png');
  } finally {
    await api('PATCH', `/portfolios/${portfolio.id}`, {
      target_model_id: original.target_model_id ?? null, model_portfolio_id: original.model_portfolio_id ?? null });
    if (model) {
      const saved = await api('GET', `/target-models/${model.id}`);
      await api('DELETE', `/target-models/${model.id}?expected_revision=${saved.revision}`);
    }
    if (group) {
      const saved = await api('GET', `/equivalent-groups/${encodeURIComponent(group.id)}`);
      await api('DELETE', `/equivalent-groups/${encodeURIComponent(group.id)}?expected_revision=${saved.revision}`);
    }
    const current = await api('GET', orgPath);
    await api('PATCH', orgPath, { ...originalOrg, expected_revision: current.revision });
  }
  console.log('E2E strumenti equivalenti: gruppo da Modelli, riga e fetta del gruppo, confronto, scelta del membro nel riallineamento.');
}
