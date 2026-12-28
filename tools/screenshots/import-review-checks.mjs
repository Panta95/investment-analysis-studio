import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { join, resolve } from 'node:path';
import { themes, widths } from './coverage.mjs';

export async function checkImportReview({ page, api, base, out }) {
  const root = resolve(import.meta.dirname, '../..');
  const card = (await api('GET', '/cards')).results.find(c => c.instrument_type === 'etf' && c.currency === 'EUR');
  const samples = JSON.parse(execFileSync(join(process.env.VENV_DIR || join(root, 'backend/.venv'), 'bin/python'), ['-c', `
import base64,json,os,sys
from _broker_import_support import cells,pdf,ISIN,BOND_ISIN
from test_import_review import corrected_cells,negative_cells
from app.db.instrument_cards import insert_instrument_card
assert os.environ.get('APP_TEST_INSTANCE')=='1'
card=insert_instrument_card({'primary_identifier':BOND_ISIN,'primary_identifier_type':'isin','isin':BOND_ISIN,'instrument_type':'bond','currency':'EUR','name':'Bond rateo negativo','morningstar_item_range':0,'status':'active'})
def document(values):
 return base64.b64encode(pdf([(x,y,sys.argv[1] if t==ISIN else t) for x,y,t in values])).decode()
negative=[(x,y,{'TRANS-ANONIMO':'BOND-EXECUTION','ORDER-ANONIMO':'BOND-ORDER'}.get(t,t)) for x,y,t in negative_cells()]
third=[(x,y,{'28,10000':'28,20000','1492,25 EUR':'1497,55 EUR'}.get(t,t)) for x,y,t in corrected_cells()]
print(json.dumps({'first':document(cells()),'second':document(corrected_cells()),'third':document(third),'negative':document(negative),'bond':card['id']}))
`, card.isin], { env: { ...process.env, PYTHONPATH: `${root}/backend:${root}/backend/tests` }, encoding: 'utf8' }));
  const account = await api('POST', '/accounts', { name: 'Conto riconciliazione', opening_balance: 50000 });
  const portfolio = await api('POST', '/portfolios', { name: 'Confronto PDF omonimi', kind: 'real', account_id: account.id });
  await page.goto(`${base}/portfolios/real/${portfolio.id}/imports`);
  async function upload(content) {
    await page.waitForFunction(() => { const el = document.querySelector('input[type=file]'); return el && !el.disabled; });
    const response = page.waitForResponse(r => r.url().endsWith(`/portfolios/${portfolio.id}/imports`) && r.request().method() === 'POST');
    await page.locator('input[type=file]').setInputFiles({ name: 'contabile.pdf', mimeType: 'application/pdf', buffer: Buffer.from(content, 'base64') });
    assert((await response).ok());
    await page.waitForFunction(() => !document.querySelector('input[type=file]').disabled);
  }
  await upload(samples.first);
  await upload(samples.second);
  let row = page.locator('.import-row[data-status=incomplete]');
  await row.getByRole('button', { name: 'Controlla / completa' }).click();
  const comparison = row.locator('.import-source-comparison');
  await comparison.waitFor();
  assert.equal(await comparison.locator('select').count(), 0, 'Il confronto non usa menu di riconciliazione');
  assert.equal(await row.locator('.withholding-fields').evaluate(el => el.open), false, 'Gestione imposta nelle opzioni avanzate chiuse');
  assert((await comparison.innerText()).includes('28,1'));
  assert((await comparison.innerText()).includes('28,06'));
  assert.equal(await comparison.locator('.import-comparison-head strong').count(), 2);
  assert.notEqual(await comparison.locator('.import-comparison-head strong').nth(0).innerText(), await comparison.locator('.import-comparison-head strong').nth(1).innerText());
  for (const theme of themes(['light', 'dark'])) {
    await page.evaluate(theme => { localStorage.setItem('analisi-tema', theme); document.documentElement.dataset.theme = theme; }, theme);
    for (const width of widths([1440, 375, 320])) {
      await page.setViewportSize({ width, height: 1100 });
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
      await page.screenshot({ path: join(out, `imports-review-${width}-${theme}.png`), fullPage: true });
    }
  }
  await page.setViewportSize({ width: 1440, height: 1100 });
  // The left column is the newly uploaded PDF; choose the original on the right.
  const resolved = page.waitForResponse(r => r.url().includes('/import-rows/') && r.request().method() === 'PATCH');
  await comparison.getByRole('button', { name: 'Usa i dati di questo documento', exact: true }).nth(1).click();
  assert((await resolved).ok());
  await page.locator('.import-row[data-status=ready]').waitFor();
  const batch = new URL(page.url()).searchParams.get('batch');
  let preview = await api('GET', `/imports/${batch}`);
  assert.equal(preview.rows.find(r => r.status === 'ready').payload.price, 28.06);
  await upload(samples.third);
  row = page.locator('.import-row[data-status=incomplete]');
  await row.getByRole('button', { name: 'Controlla / completa' }).click();
  await row.locator('.import-comparison-head').getByText(/Fonte scelta/).waitFor();
  await row.locator('.import-comparison-head').getByText(/Da verificare/).waitFor();
  await page.screenshot({ path: join(out, 'imports-review-new-copy.png'), fullPage: true });
  const headers = await row.locator('.import-comparison-head strong').allTextContents();
  await row.getByRole('button', { name: 'Usa i dati di questo documento', exact: true }).nth(headers.findIndex(text => text.includes('Fonte scelta'))).click();
  await page.locator('.import-row[data-status=ready]').waitFor();
  preview = await api('GET', `/imports/${batch}`);
  assert.equal(preview.rows.find(r => r.status === 'ready').payload.price, 28.06);
  await upload(samples.negative);
  row = page.locator('.import-row').filter({ hasText: 'Bond' });
  // The parsed PDF name is anonymized, so identify the bond by its API row ID.
  preview = await api('GET', `/imports/${batch}`);
  const negative = preview.rows.find(r => r.payload.card_id === samples.bond);
  assert.equal(negative.status, 'ready');
  assert.equal(negative.cash_amount, -23894.76);
  row = page.locator('.import-row[data-status=ready]').last();
  await row.getByRole('button', { name: 'Controlla / completa' }).click();
  await row.getByLabel('Rateo di regolamento', { exact: true }).fill('-22,19');
  await row.getByRole('button', { name: 'Salva correzioni e ricontrolla' }).click();
  await row.getByRole('button', { name: 'Controlla / completa' }).waitFor();
  await page.screenshot({ path: join(out, 'imports-review-rateo-negativo.png'), fullPage: true });
  await page.getByRole('button', { name: 'Seleziona le pronte' }).click();
  await page.getByRole('button', { name: 'Registra 2 operazioni', exact: true }).click();
  const committed = page.waitForResponse(r => r.url().endsWith(`/imports/${batch}/commit`));
  await page.getByRole('alertdialog').getByRole('button', { name: 'Registra operazioni', exact: true }).click();
  const result = await committed;
  assert(result.ok(), await result.text());
  const txs = (await api('GET', `/portfolios/${portfolio.id}/transactions`)).results;
  assert.equal(txs.find(t => t.card_id === samples.bond).accrued_interest, -22.19);
  assert.equal(txs.find(t => t.card_id === samples.bond).amount_eur, -23894.76);
  console.log('E2E riconciliazione OK: PDF affiancati e omonimi, scelta della fonte esatta, rateo negativo e registrazione.');
}
