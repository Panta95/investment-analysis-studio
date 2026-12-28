import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { join, resolve } from 'node:path';
import { themes, widths } from './coverage.mjs';

export async function checkImportSelection({ page, api, base, out }) {
  const root = resolve(import.meta.dirname, '../..');
  const card = (await api('GET', '/cards')).results.find(c => c.instrument_type === 'etf' && c.currency === 'EUR');
  const samples = JSON.parse(execFileSync(join(process.env.VENV_DIR || join(root, 'backend/.venv'), 'bin/python'), ['-c', `
import base64,json,sys
from _broker_import_support import cells,pdf,ISIN
result=[]
for index,quantity in enumerate([50,50,50,50,50,5,80]):
 changes={ISIN:sys.argv[1],'53,000':f'{quantity},000','28,06000':'74,55000','2,95 EUR':'0,00 EUR','1490,13 EUR':f'{quantity*74.55:.2f}'.replace('.',',')+' EUR'}
 data=[(x,y,changes.get(t,t)) for x,y,t in cells()]+[(40,450,f'Documento {index}')]
 result.append(base64.b64encode(pdf(data)).decode())
print(json.dumps(result))
`, card.isin], { env: { ...process.env, PYTHONPATH: `${root}/backend:${root}/backend/tests` }, encoding: 'utf8' }));
  const account = await api('POST', '/accounts', { name: 'Conto aggregazione selezione', opening_balance: 50000 });
  const portfolio = await api('POST', '/portfolios', { name: 'Sette contabili dello stesso ordine', kind: 'real', account_id: account.id });
  const txPath = `/portfolios/${portfolio.id}/transactions`;
  await page.goto(`${base}/portfolios/real/${portfolio.id}/imports`);
  // Reproduce browsers/HTTP LAN origins where getRandomValues exists but randomUUID does not.
  await page.evaluate(() => Object.defineProperty(crypto, 'randomUUID', { value: undefined, configurable: true }));
  assert.equal(await page.evaluate(() => typeof crypto.randomUUID), 'undefined');
  await page.waitForFunction(() => document.querySelector('input[type=file]')?.disabled === false);
  const files = samples.map((content, index) => ({ name: `contabile-${index + 1}.pdf`, mimeType: 'application/pdf', buffer: Buffer.from(content, 'base64') }));
  await page.locator('input[type=file]').setInputFiles(files);
  await page.waitForFunction(() => document.querySelectorAll('.import-row').length === 7 && !document.querySelector('input[type=file]').disabled);
  // Le sette contabili stanno sotto la riga dell'ordine, che le somma senza selezione.
  const order = page.locator('.import-order');
  await order.waitFor();
  assert((await order.innerText()).includes('7 contabili'));
  assert((await order.innerText()).includes('24.974,25'));
  assert.equal(await page.locator('.import-row input[type=checkbox]:enabled').count(), 0);
  assert.equal(await page.getByRole('button', { name: /^Registra \d/ }).count(), 0);
  async function screenshots(stage) {
    for (const theme of themes(['light', 'dark'])) {
      await page.evaluate(theme => { localStorage.setItem('analisi-tema', theme); document.documentElement.dataset.theme = theme; }, theme);
      for (const width of widths([1440, 375, 320])) {
        await page.setViewportSize({ width, height: 1100 });
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `Overflow selezione ${stage}/${width}/${theme}`);
        await page.screenshot({ path: join(out, `imports-selezione-${stage}-${width}-${theme}.png`), fullPage: true });
      }
    }
  }
  // Il comando che somma tutti gli ordini in un colpo, con il loro numero.
  await page.getByRole('button', { name: 'Aggrega tutti gli ordini 1', exact: true }).waitFor();
  await screenshots('anteprima');
  let response = page.waitForResponse(r => r.url().endsWith('/aggregate'));
  await order.getByRole('button', { name: 'Aggrega in un’operazione', exact: true }).click();
  assert((await response).ok());
  await page.locator('.import-row[data-status=ready]').waitFor();
  const batch = new URL(page.url()).searchParams.get('batch');
  let preview = await api('GET', `/imports/${batch}`);
  const row = preview.rows.find(r => r.status === 'ready');
  assert.equal(row.payload.quantity, 335);
  assert.equal(row.payload.price, 74.55);
  assert.equal(row.source.order_executions.length, 7);
  assert.equal(row.cash_amount, -24974.25);
  assert.equal((await api('GET', txPath)).total, 0);
  await page.getByText('Dettaglio degli eseguiti', { exact: true }).click();
  await screenshots('aggregata');
  async function commit() {
    await page.getByRole('button', { name: 'Registra 1 operazione', exact: true }).click();
    const response = page.waitForResponse(r => r.url().endsWith('/commit'));
    await page.getByRole('alertdialog').getByRole('button', { name: 'Registra operazioni', exact: true }).click();
    assert((await response).ok());
    await page.getByText('Nessuna operazione da lavorare.', { exact: false }).waitFor();
  }
  await commit();
  const original = (await api('GET', txPath)).results[0];
  assert.equal(original.quantity, 335);
  assert.equal((await api('GET', `/accounts/${account.id}`)).balance, 25025.75);
  await page.setViewportSize({ width: 1440, height: 1100 });
  for (const direction of ['undo', 'redo']) {
    response = page.waitForResponse(r => r.url().endsWith(`/history/${direction}`));
    await page.locator('header.app-header').getByRole('button', { name: direction === 'undo' ? /^Annulla:/ : /^Ripeti:/ }).click();
    assert((await response).ok());
    assert.equal((await api('GET', txPath)).total, direction === 'undo' ? 0 : 1);
  }
  await page.waitForFunction(() => document.querySelector('input[type=file]')?.disabled === false);
  await page.locator('input[type=file]').setInputFiles(files[0]);
  const add = page.getByRole('button', { name: /^Aggiungi come nuova tranche/ });
  await add.waitFor();
  assert.equal((await api('GET', txPath)).results[0].quantity, 335);
  await add.click();
  // Una sola contabile nuova, ma l'ordine ha già una tranche registrata: si aggiunge a quella.
  const extend = order.getByRole('button', { name: 'Aggiungi all’operazione registrata', exact: true });
  await extend.waitFor();
  assert((await order.innerText()).includes('385'));
  // Stavolta dal comando di tutti gli ordini: chiede conferma e fa lo stesso lavoro.
  response = page.waitForResponse(r => r.url().endsWith('/aggregate-orders'));
  await page.getByRole('button', { name: 'Aggrega tutti gli ordini 1', exact: true }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: "Aggrega l'ordine", exact: true }).click();
  const bulk = await response;
  assert(bulk.ok());
  assert.deepEqual((await bulk.json()).skipped, []);
  await page.getByText('1 ordine aggregato', { exact: false }).waitFor();
  await page.locator('.import-row[data-status=integration]').waitFor();
  await commit();
  const updated = (await api('GET', txPath)).results;
  assert.equal(updated.length, 1);
  assert.equal(updated[0].id, original.id);
  assert.equal(updated[0].quantity, 385);
  console.log('E2E ordine raggruppato OK: 7 PDF, copie identiche, 335 quote, liquidità, undo/redo, duplicato esplicito, aggiornamento e «Aggrega tutti gli ordini».');
}
