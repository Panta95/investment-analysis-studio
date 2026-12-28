import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { join, resolve } from 'node:path';
import { themes, widths } from './coverage.mjs';

// Una singola operazione in bozza si elimina con il suo PDF; l'ultima chiude la bozza.
export async function checkImportRowDelete({ page, api, base, out }) {
  const root = resolve(import.meta.dirname, '../..');
  const card = (await api('GET', '/cards')).results.find(c => c.instrument_type === 'etf' && c.currency === 'EUR');
  const samples = JSON.parse(execFileSync(join(process.env.VENV_DIR || join(root, 'backend/.venv'), 'bin/python'), ['-c', `
import base64,json,sys
from _broker_import_support import xlsx,trade_row,pdf,cells,ISIN
values=[(x,y,sys.argv[1] if v==ISIN else v) for x,y,v in cells()]
print(json.dumps({'xlsx':base64.b64encode(xlsx([trade_row(isin=sys.argv[1],date='08/05/2025')])).decode(),'pdf':base64.b64encode(pdf(values)).decode()}))
`, card.isin], { env: { ...process.env, PYTHONPATH: `${root}/backend:${root}/backend/tests` }, encoding: 'utf8' }));
  const account = await api('POST', '/accounts', { name: 'Conto eliminazione riga', opening_balance: 10000 });
  const portfolio = await api('POST', '/portfolios', { name: 'Eliminazione di una riga in bozza', kind: 'real', account_id: account.id });
  await page.goto(`${base}/portfolios/real/${portfolio.id}/imports`);
  await page.waitForFunction(() => document.querySelector('input[type=file]')?.disabled === false);
  await page.locator('input[type=file]').setInputFiles([
    { name: 'movimenti.xlsx', mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', buffer: Buffer.from(samples.xlsx, 'base64') },
    { name: 'contabile.pdf', mimeType: 'application/pdf', buffer: Buffer.from(samples.pdf, 'base64') },
  ]);
  await page.waitForFunction(() => document.querySelectorAll('.import-row').length === 2 && !document.querySelector('input[type=file]').disabled);
  const batch = new URL(page.url()).searchParams.get('batch');
  const rows = (await api('GET', `/imports/${batch}`)).rows;
  const pdfRow = page.locator(`.import-row[data-row-id="${rows.find(r => r.source.source_kind === 'pdf').id}"]`);
  // "Elimina dalla bozza" sta nel dettaglio della riga, che si apre dalla freccia.
  await pdfRow.getByRole('button', { name: 'Controlla / completa', exact: true }).click();
  await pdfRow.getByRole('button', { name: 'Elimina dalla bozza', exact: true }).click();
  let dialog = page.getByRole('alertdialog');
  assert((await dialog.innerText()).includes('contabile.pdf'));
  await dialog.getByRole('button', { name: 'Annulla', exact: true }).click();
  assert.equal(await page.locator('.import-row').count(), 2);
  await pdfRow.getByRole('button', { name: 'Elimina dalla bozza', exact: true }).click();
  dialog = page.getByRole('alertdialog');
  for (const theme of themes(['light', 'dark'])) {
    await page.evaluate(theme => { localStorage.setItem('analisi-tema', theme); document.documentElement.dataset.theme = theme; }, theme);
    for (const width of widths([1440, 320])) {
      await page.setViewportSize({ width, height: 1000 });
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `Overflow elimina riga ${width}/${theme}`);
      await page.screenshot({ path: join(out, `imports-elimina-riga-${width}-${theme}.png`), fullPage: true });
    }
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.evaluate(() => { localStorage.setItem('analisi-tema', 'light'); document.documentElement.dataset.theme = 'light'; });
  let response = page.waitForResponse(r => r.url().includes('/import-rows/') && r.request().method() === 'DELETE');
  await dialog.getByRole('button', { name: 'Elimina dalla bozza', exact: true }).click();
  assert((await response).ok());
  await page.getByText('Operazione eliminata dalla bozza. Documenti eliminati: contabile.pdf.', { exact: true }).waitFor();
  await page.waitForFunction(() => document.querySelectorAll('.import-row').length === 1);
  const preview = await api('GET', `/imports/${batch}`);
  assert.deepEqual(preview.documents.map(d => d.filename), ['movimenti.xlsx']);
  response = page.waitForResponse(r => r.url().includes('/import-rows/') && r.request().method() === 'DELETE');
  await page.locator('.import-row').getByRole('button', { name: 'Controlla / completa', exact: true }).click();
  await page.locator('.import-row').getByRole('button', { name: 'Elimina dalla bozza', exact: true }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Elimina dalla bozza', exact: true }).click();
  assert((await response).ok());
  await page.waitForURL(url => !url.searchParams.has('batch'));
  await page.getByText(/la bozza non conteneva altro ed è stata chiusa/).waitFor();
  assert.deepEqual(await api('GET', `/portfolios/${portfolio.id}/imports`), []);
  assert.equal((await api('GET', `/portfolios/${portfolio.id}/transactions`)).total, 0);
  console.log('E2E eliminazione riga in bozza OK: conferma, PDF eliminato, bozza vuota chiusa.');
}
