import assert from 'node:assert/strict';
import { join } from 'node:path';
import { addToComparison } from './coverage.mjs';

const percent = value => `${value.toLocaleString('it-IT', { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%`;

/**
 * Sovrapposizione fra ETF nella scheda Composizione dell'analisi: la matrice si legge
 * per verso, e le zone del "diagramma di Venn" (A e B, tutte di A, A senza B) si
 * scelgono senza rilanciare il confronto delle composizioni.
 */
export async function checkEtfOverlap({ page, base, out, cards }) {
  const etfs = cards.filter(card => card.instrument_type === 'etf').slice(0, 2);
  assert.equal(etfs.length, 2, 'Servono due ETF con composizione nella fixture');
  await page.goto(`${base}/analysis`);
  await page.locator('.cmp-empty').waitFor();
  await addToComparison(page, ...etfs.map(card => card.name));
  const comparison = page.waitForResponse(r => r.url().endsWith('/instruments/holdings/compare'));
  await page.getByRole('region', { name: 'Selezione del confronto' }).getByRole('button', { name: 'Calcola', exact: true }).click();
  await page.getByRole('heading', { name: 'Andamento in base 100', exact: true }).waitFor();
  await page.getByRole('navigation', { name: 'Risultati del confronto' }).getByRole('button', { name: 'Composizione', exact: true }).click();
  const response = await comparison;
  assert(response.ok(), await response.text());
  const body = await response.json();
  const [pair] = body.overlaps;
  assert(pair && pair.shared_weight_a_pct > 0 && pair.shared_weight_b_pct > 0, 'Coppia senza pesi in comune per verso');
  let requests = 0;
  page.on('request', request => { if (request.url().endsWith('/instruments/holdings/compare')) requests += 1; });

  const card = page.locator('.card', { has: page.getByRole('heading', { name: 'Sovrapposizione degli ETF', exact: true }) });
  const region = card.locator('.ovl-region');
  const tiles = card.locator('.measure-strip');
  // Con due ETF si parte dall'intersezione, e ciascun ETF dice quanto pesa la parte in comune.
  await region.getByText('Società presenti in', { exact: false }).waitFor();
  const tileText = await tiles.innerText();
  for (const value of [pair.shared_weight_a_pct, pair.shared_weight_b_pct]) {
    assert(tileText.includes(percent(value)), `Peso in comune per verso ${percent(value)} assente: ${tileText}`);
  }
  // La matrice è la stessa misura, una casella per verso.
  assert.equal(await card.locator('.heat-cell-button').count(), 2);
  await page.screenshot({ path: join(out, 'e2e-overlap-pair.png'), fullPage: true });

  // A senza B: la colonna di B sparisce, e ogni società è in un solo fondo.
  const groups = card.getByRole('group', { name: /: la società/ });
  await groups.nth(1).getByRole('button', { name: 'Esclude', exact: true }).click();
  await region.getByText('che non sono in', { exact: false }).waitFor();
  const rows = card.locator('.ovl-table tbody tr');
  if (await rows.count()) {
    assert.equal(await card.locator('.ovl-table thead th').count(), 3, 'Colonna dell’ETF escluso ancora in tabella');
    assert.equal(await rows.first().locator('td').last().innerText(), '1 fondo');
  }

  // Tutte le società del primo ETF: anche quelle che il secondo non ha.
  await groups.nth(1).getByRole('button', { name: 'Indifferente', exact: true }).click();
  await region.getByText('Tutte le società di', { exact: false }).waitFor();
  const own = body.companies.filter(company => company.per_etf.some(item => item.card_id === pair.card_a_id || item.card_id === pair.card_b_id));
  assert(own.length > pair.shared_count, 'Le società in un solo ETF non arrivano dal server');

  // Una casella della matrice torna all'intersezione della coppia, e si accende.
  const cell = card.locator('.heat-cell-button').first();
  await cell.click();
  assert.equal(await cell.getAttribute('aria-pressed'), 'true');
  await region.getByText('Società presenti in', { exact: false }).waitFor();

  // Ordinare per il secondo ETF.
  const header = card.locator('.ovl-table thead th').nth(2);
  await header.getByRole('button').click();
  assert.equal(await header.getAttribute('aria-sort'), 'descending');
  assert.equal(requests, 0, 'Cambiare zona ha richiesto di nuovo le composizioni');
}
