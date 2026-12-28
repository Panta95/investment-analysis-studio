// Piano di un profilo gestito: "Lavori per" dal menu del profilo, stati e
// composizione affiancati, nuovo stato nel pannello laterale, piano per categoria
// e calendario come linea del tempo. Alla fine torna ai propri dati ed elimina il
// profilo creato, così i controlli successivi trovano l'app com'era.
import assert from 'node:assert/strict';
import { join } from 'node:path';

export async function checkPlan({ page, api, base, out }) {
  const cards = (await api('GET', '/cards')).results
    .filter(c => c.instrument_type === 'etf' && c.currency === 'EUR');
  assert(cards.length >= 2, 'Fixture senza due ETF in EUR');
  const [first, second] = cards;
  const profile = await api('POST', '/profiles', { display_name: 'Profilo E2E piano' });
  try {
    // Si lavora per il profilo dal menu del profilo: avatar ambra e striscia.
    await page.goto(`${base}/wealth`);
    await page.getByRole('button', { name: /^Menu del profilo/ }).click();
    await page.getByRole('radio', { name: /Profilo E2E piano/ }).click();
    await page.locator('.acting-strip').getByText('Profilo E2E piano').waitFor();
    assert(await page.locator('.avatar-button .avatar-acting').count(), 'Avatar non ambra mentre si lavora per un altro');

    await api('POST', '/target-models', { name: 'Obiettivo E2E piano', categories: [
      { category_id: 'equity', weight_pct: 60, instruments: [{ card_id: first.id, weight_pct: 100 }] },
      { category_id: 'bonds', weight_pct: 35, instruments: [{ card_id: second.id, weight_pct: 100 }] },
      { category_id: 'cash', weight_pct: 5, instruments: [] },
    ] });
    await api('POST', '/portfolio-states', { as_of: '2026-09-30', note: 'Estratto conto E2E', cash: 2000,
      rows: [{ card_id: first.id, quantity: 10, category_id: 'equity' }] });

    await page.getByRole('navigation').getByRole('link', { name: 'Piano', exact: true }).click();
    await page.getByRole('heading', { name: /Piano verso l’obiettivo/ }).waitFor();
    const states = page.locator('.state-table');
    await states.getByText('30/09/2026').waitFor();
    await page.getByRole('heading', { name: 'Composizione al 30/09/2026' }).waitFor();

    // Il piano: righe per categoria, con l'Obbligazionario da comprare e la liquidità.
    const rows = page.locator('.plan-rows');
    await rows.locator('.group-row').filter({ hasText: /^\s*Azionario/ }).waitFor();
    await rows.locator('.group-row').filter({ hasText: 'Obbligazionario' }).waitFor();
    await rows.locator('.group-row').filter({ hasText: 'Liquidità' }).waitFor();
    const buy = rows.locator('tr.plan-row').filter({ hasText: second.name });
    assert.match(await buy.innerText(), /Compra/);
    await page.locator('.plan-timeline .tl-row').first().waitFor();
    assert.match(await page.locator('.measure-strip').innerText(), /contro il 5,0% dell’obiettivo/);
    await page.screenshot({ path: join(out, 'plan-desktop.png'), fullPage: true });

    // Nuovo stato nel pannello laterale, precompilato dall'ultimo.
    await page.getByRole('button', { name: 'Nuovo stato', exact: true }).click();
    const panel = page.locator('dialog.side-panel');
    await panel.getByRole('heading', { name: 'Nuovo stato dal 30/09/2026' }).waitFor();
    await panel.getByRole('button', { name: 'Acquisti e vendite', exact: true }).click();
    await panel.getByLabel('Variazione 1', { exact: true }).fill('5');
    await panel.getByLabel('Variazione liquidità (€)', { exact: true }).fill('-500');
    await page.screenshot({ path: join(out, 'plan-new-state.png') });
    const saved = page.waitForResponse(r => r.url().endsWith('/portfolio-states') && r.request().method() === 'POST');
    await panel.getByRole('button', { name: 'Salva stato', exact: true }).click();
    assert((await saved).ok(), 'Nuovo stato non salvato');
    await panel.waitFor({ state: 'detached' });
    await states.locator('tbody tr').nth(1).waitFor();
    // Lo stato salvato è quello scelto: il piano parte da lì.
    const today = new Date().toLocaleDateString('it-IT', { day: '2-digit', month: '2-digit', year: 'numeric' });
    assert.match(await states.locator('tr.is-selected').innerText(), new RegExp(today.replaceAll('/', '\\/')));

    // Si sceglie lo stato precedente dalla riga e lo si elimina dal menu ⋯.
    await states.locator('tbody tr').filter({ hasText: '30/09/2026' }).click();
    await page.getByRole('heading', { name: 'Composizione al 30/09/2026' }).waitFor();
    await page.getByRole('button', { name: 'Azioni sullo stato al 30/09/2026', exact: true }).click();
    await page.getByRole('menuitem', { name: /Elimina stato/ }).click();
    await page.getByRole('alertdialog').getByRole('button', { name: 'Elimina', exact: true }).click();
    await page.getByRole('status').getByText('Stato eliminato.').waitFor();
    await states.locator('tbody tr').nth(1).waitFor({ state: 'detached' });
  } finally {
    await api('POST', '/auth/acting', { user_id: null });
    await api('DELETE', `/profiles/${profile.id}`);
  }
}
