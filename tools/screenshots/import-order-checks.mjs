import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { join, resolve } from 'node:path';
import { themes, widths } from './coverage.mjs';

export async function checkImportOrders({ page, api, base, out }) {
  const card = (await api('GET', '/cards')).results.find(c => c.instrument_type === 'etf' && c.currency === 'EUR');
  const root = resolve(import.meta.dirname, '../..');
  const documents = JSON.parse(execFileSync(join(process.env.VENV_DIR || join(root, 'backend/.venv'), 'bin/python'), ['-c', `
import base64,json,sys
from _broker_import_support import cells,partial_cells,pdf,ISIN
def document(values):
    return base64.b64encode(pdf([(x,y,sys.argv[1] if t==ISIN else t) for x,y,t in values])).decode()
print(json.dumps([document(cells()),document(partial_cells()),document(partial_cells(reference='THIRD')),document(cells()+[(40,450,'Rigenerato')])]))
`, card.isin], { env: { ...process.env, PYTHONPATH: `${root}/backend:${root}/backend/tests` }, encoding: 'utf8' }));
  const account = await api('POST', '/accounts', { name: 'Conto eseguiti parziali', opening_balance: 10000 });
  const portfolio = await api('POST', '/portfolios', { name: 'Ordine con eseguiti parziali', kind: 'real', account_id: account.id });
  const txPath = `/portfolios/${portfolio.id}/transactions`;
  await page.goto(`${base}/portfolios/real/${portfolio.id}/imports`);
  async function upload(index) {
    await page.waitForFunction(() => { const el = document.querySelector('input[type=file]'); return el && !el.disabled; });
    const response = page.waitForResponse(r => r.url().endsWith(`/portfolios/${portfolio.id}/imports`) && r.request().method() === 'POST');
    await page.locator('input[type=file]').setInputFiles({ name: 'eseguito.pdf', mimeType: 'application/pdf', buffer: Buffer.from(documents[index], 'base64') });
    assert((await response).ok());
    await page.waitForFunction(() => !document.querySelector('input[type=file]').disabled);
  }
  async function commit() {
    await page.getByRole('button', { name: 'Seleziona le pronte' }).click();
    await page.getByRole('button', { name: 'Registra 1 operazione', exact: true }).click();
    const response = page.waitForResponse(r => r.url().endsWith('/commit') && r.request().method() === 'POST');
    await page.getByRole('alertdialog').getByRole('button', { name: 'Registra operazioni', exact: true }).click();
    assert((await response).ok());
    await page.getByText('Nessuna operazione da lavorare.', { exact: false }).waitFor();
  }
  await upload(0);
  await page.locator('.import-row[data-status=ready]').waitFor();
  await upload(1);
  const row = page.locator('.import-row[data-status=ready]');
  assert.equal(await row.count(), 1);
  await row.getByRole('button', { name: 'Controlla / completa' }).click();
  await row.getByText('Ordine ORDER-ANONIMO · 2 eseguiti aggregati', { exact: true }).waitFor();
  assert((await row.innerText()).includes('28,0788'));
  await row.getByText('Dettaglio degli eseguiti', { exact: true }).click();
  assert((await row.innerText()).includes('TRANS-SECONDO'));
  for (const theme of themes(['light', 'dark'])) {
    await page.evaluate(theme => { localStorage.setItem('analisi-tema', theme); document.documentElement.dataset.theme = theme; }, theme);
    for (const width of widths([1440, 375, 320])) {
      await page.setViewportSize({ width, height: 1000 });
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `Overflow ordine ${width}/${theme}`);
      await page.screenshot({ path: join(out, `imports-ordine-${width}-${theme}.png`), fullPage: true });
    }
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.evaluate(() => { localStorage.setItem('analisi-tema', 'light'); document.documentElement.dataset.theme = 'light'; });
  await commit();
  let transactions = await api('GET', txPath);
  assert.equal(transactions.total, 1);
  const id = transactions.results[0].id;
  assert.equal(transactions.results[0].quantity, 100);
  assert.equal(transactions.results[0].amount_eur, -2813.78);
  await upload(2);
  const update = page.locator('.import-row[data-status=integration]');
  await update.waitFor();
  await update.getByRole('button', { name: 'Controlla / completa' }).click();
  assert.equal(await update.locator('.import-comparison-choices button[aria-pressed=true]').getAttribute('data-transaction-id'), id);
  assert.equal((await api('GET', txPath)).results[0].quantity, 100);
  await page.screenshot({ path: join(out, 'imports-ordine-integrazione.png'), fullPage: true });
  await commit();
  transactions = await api('GET', txPath);
  assert.equal(transactions.total, 1);
  assert.equal(transactions.results[0].id, id);
  assert.equal(transactions.results[0].quantity, 147);
  for (const direction of ['undo', 'redo']) {
    const response = page.waitForResponse(r => r.url().endsWith(`/history/${direction}`));
    await page.locator('header.app-header').getByRole('button', { name: direction === 'undo' ? /^Annulla:/ : /^Ripeti:/ }).click();
    assert((await response).ok());
    assert.equal((await api('GET', txPath)).results[0].quantity, direction === 'undo' ? 100 : 147);
  }
  await upload(3);
  assert.equal(await page.locator('.import-row').count(), 0);
  assert.equal((await api('GET', txPath)).results[0].quantity, 147);
  console.log('E2E ordini OK: media ponderata, dettaglio eseguiti, desktop/mobile, integrazione, undo/redo e PDF rigenerato.');
}
