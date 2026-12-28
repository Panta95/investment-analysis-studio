import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { join, resolve } from 'node:path';
import { themes, widths } from './coverage.mjs';

export async function checkImportParts({ page, api, base, out }) {
  const root = resolve(import.meta.dirname, '../..');
  const card = (await api('GET', '/cards')).results.find(c => c.instrument_type === 'etf' && c.currency === 'EUR');
  const samples = JSON.parse(execFileSync(join(process.env.VENV_DIR || join(root, 'backend/.venv'), 'bin/python'), ['-c', `
import base64,json,sys
from _broker_import_support import cells,pdf,ISIN
def document(quantity,total,copy=False):
 changes={ISIN:sys.argv[1],'53,000':quantity,'28,06000':'149,69380','2,95 EUR':'0,00 EUR','1490,13 EUR':total}
 values=[(x,y,changes.get(t,t)) for x,y,t in cells()]
 if copy: values.append((40,450,'Copia rigenerata'))
 return base64.b64encode(pdf(values)).decode()
print(json.dumps([document('53,000','7933,77 EUR'),document('47,000','7035,61 EUR'),document('53,000','7933,77 EUR',True)]))
`, card.isin], { env: { ...process.env, PYTHONPATH: `${root}/backend:${root}/backend/tests` }, encoding: 'utf8' }));
  const account = await api('POST', '/accounts', { name: 'Conto tranche', opening_balance: 50000 });
  const portfolio = await api('POST', '/portfolios', { name: 'Tranche con riferimento uguale', kind: 'real', account_id: account.id });
  const txPath = `/portfolios/${portfolio.id}/transactions`;
  await page.goto(`${base}/portfolios/real/${portfolio.id}/imports`);
  async function upload(index) {
    await page.waitForFunction(() => { const el = document.querySelector('input[type=file]'); return el && !el.disabled; });
    const response = page.waitForResponse(r => r.url().endsWith(`/portfolios/${portfolio.id}/imports`) && r.request().method() === 'POST');
    await page.locator('input[type=file]').setInputFiles({ name: 'contabile.pdf', mimeType: 'application/pdf', buffer: Buffer.from(samples[index], 'base64') });
    const result = await response;
    assert(result.ok(), await result.text());
    await page.waitForFunction(() => !document.querySelector('input[type=file]').disabled);
  }
  await upload(0);
  await upload(1);
  const row = page.locator('.import-row[data-status=incomplete]');
  await row.getByRole('button', { name: 'Controlla / completa' }).click();
  const choice = row.locator('.import-aggregate-choice');
  await choice.waitFor();
  assert((await choice.innerText()).includes('149,6938'));
  assert((await choice.innerText()).includes('14.969,38'));
  assert.equal((await api('GET', txPath)).total, 0);
  for (const theme of themes(['light', 'dark'])) {
    await page.evaluate(theme => { localStorage.setItem('analisi-tema', theme); document.documentElement.dataset.theme = theme; }, theme);
    for (const width of widths([1440, 375, 320])) {
      await page.setViewportSize({ width, height: 1100 });
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
      await page.screenshot({ path: join(out, `imports-tranche-${width}-${theme}.png`), fullPage: true });
    }
  }
  const resolved = page.waitForResponse(r => r.url().includes('/import-rows/') && r.request().method() === 'PATCH');
  await choice.getByRole('button', { name: 'Aggrega queste due tranche', exact: true }).click();
  const result = await resolved;
  assert(result.ok(), await result.text());
  await page.locator('.import-row[data-status=ready]').waitFor();
  const batch = new URL(page.url()).searchParams.get('batch');
  const preview = await api('GET', `/imports/${batch}`);
  const ready = preview.rows.filter(r => r.status === 'ready');
  assert.equal(ready.length, 1);
  assert.equal(ready[0].payload.quantity, 100);
  assert.equal(ready[0].payload.price, 149.6938);
  assert.equal(ready[0].source.order_executions.length, 2);
  await page.getByRole('button', { name: 'Seleziona le pronte' }).click();
  await page.getByRole('button', { name: 'Registra 1 operazione', exact: true }).click();
  const committed = page.waitForResponse(r => r.url().endsWith(`/imports/${batch}/commit`));
  await page.getByRole('alertdialog').getByRole('button', { name: 'Registra operazioni', exact: true }).click();
  const receipt = await committed;
  assert(receipt.ok(), await receipt.text());
  assert.equal((await api('GET', txPath)).total, 1);
  assert.equal((await api('GET', `/accounts/${account.id}`)).balance, 35030.62);
  await page.setViewportSize({ width: 1440, height: 1100 });
  for (const direction of ['undo', 'redo']) {
    const response = page.waitForResponse(r => r.url().endsWith(`/history/${direction}`));
    await page.locator('header.app-header').getByRole('button', { name: direction === 'undo' ? /^Annulla:/ : /^Ripeti:/ }).click();
    assert((await response).ok());
    assert.equal((await api('GET', txPath)).total, direction === 'undo' ? 0 : 1);
  }
  await upload(2);
  assert.equal((await api('GET', txPath)).results[0].quantity, 100);
  assert.equal(await page.locator('.import-row[data-status=ready]').count(), 0);
  console.log('E2E tranche OK: stesso riferimento e prezzo, aggregazione esplicita, liquidità, undo/redo e copia rigenerata.');
}
