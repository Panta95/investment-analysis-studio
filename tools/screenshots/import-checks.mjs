// Documenti sintetici, percorso reale sulla build servita dalla sandbox offline.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { join, resolve } from 'node:path';
import { checkImportOrders } from './import-order-checks.mjs';
import { checkImportReview } from './import-review-checks.mjs';
import { checkImportParts } from './import-parts-checks.mjs';
import { checkImportSelection } from './import-selection-checks.mjs';
import { checkImportRowDelete } from './import-row-delete-checks.mjs';
import { MOBILE, themes, widths } from './coverage.mjs';

// Le azioni rare (elimina la bozza, svuota) stanno nel menu ⋯ della testata.
async function importMenuItem(page, name) {
  await page.getByRole('button', { name: "Altre azioni sull'importazione", exact: true }).click();
  return page.getByRole('menuitem', { name: new RegExp(`^${name}`) });
}
async function closeMenu(page) { await page.keyboard.press('Escape'); }

export async function checkImports({ page, context, api, base, out }) {
  async function chooseFiles(files) {
    await page.waitForFunction(() => { const input=document.querySelector('input[type=file]'); return input && !input.disabled; });
    await page.locator('input[type=file]').setInputFiles(files);
  }
  await api('POST', '/auth/login', { username: 'invarianti', password: 'invarianti-2026' });
  const card = (await api('GET', '/cards')).results.find(c => c.instrument_type === 'etf' && c.currency === 'EUR');
  const root = resolve(import.meta.dirname, '../..');
  const python = join(process.env.VENV_DIR || join(root, 'backend/.venv'), 'bin/python');
  const documents = JSON.parse(execFileSync(python, ['-c', `
import base64,json,sys
from _broker_import_support import xlsx,trade_row,pdf,cells,ISIN
rows=[trade_row(isin=sys.argv[1]),trade_row(isin=sys.argv[1],date='08/05/2025'),trade_row(isin='ZZ0000000000')]
t=trade_row(isin=sys.argv[1]);t[2]='Scarico giro Interno Depositi';t[5]=' ';rows.append(t)
values=[(x,y,sys.argv[1] if v==ISIN else v) for x,y,v in cells()]
print(json.dumps({'xlsx':base64.b64encode(xlsx(rows)).decode(),'pdf':base64.b64encode(pdf(values)).decode(),'cumulative':base64.b64encode(xlsx([trade_row(isin=sys.argv[1]),trade_row(isin=sys.argv[1],date='09/05/2025')])).decode(),'conflict':base64.b64encode(xlsx([trade_row(isin=sys.argv[1],total='1491,13')])).decode(),'bad':base64.b64encode(pdf([(20,20,'PRIVATE-PDF-CONTENT')])).decode()}))
`, card.isin], { env: { ...process.env, PYTHONPATH: `${root}/backend:${root}/backend/tests` }, encoding: 'utf8' }));
  const account = await api('POST', '/accounts', { name: 'Importazione: conto di verifica', opening_balance: 10000 });
  const portfolio = await api('POST', '/portfolios', { name: 'Importazione Fineco di prova', kind: 'real', account_id: account.id });
  const txPath = `/portfolios/${portfolio.id}/transactions`;
  await page.goto(`${base}/portfolios/real/${portfolio.id}?tab=transactions`);
  await page.getByRole('link', { name: 'Importa Excel / PDF' }).click();
  const file = { name: 'storico-anonimo.xlsx', mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', buffer: Buffer.from(documents.xlsx, 'base64') };
  // Durante il caricamento la barra dice quale documento è in lavorazione e quanti ne restano.
  const uploadUrl = `**/api/portfolios/${portfolio.id}/imports`;
  let releaseUpload;
  const held = new Promise(resolve => { releaseUpload = resolve; });
  await page.route(uploadUrl, async route => { if (route.request().method() === 'POST') await held; await route.continue(); });
  await chooseFiles(file);
  const meter = page.getByRole('progressbar', { name: 'Documenti elaborati' });
  await meter.waitFor();
  assert.equal(await meter.getAttribute('aria-valuetext'), '0 di 1 documenti elaborati');
  assert.match(await page.locator('.import-progress').innerText(), /Documento 1 di 1[\s\S]*storico-anonimo\.xlsx/);
  releaseUpload();
  await page.locator('.import-row[data-status=ready]').first().waitFor();
  await page.unroute(uploadUrl);
  assert.equal(await meter.count(), 0, 'La barra resta dopo il caricamento');
  assert.equal(await page.locator('.import-row[data-status=ready]').count(), 2);
  assert.equal(await page.locator('.import-row[data-status=incomplete]').count(), 1);
  assert.equal(await page.locator('.import-row[data-status=excluded]').count(), 0);
  await page.getByRole('button', { name: /^Tutte / }).click();
  assert.equal(await page.locator('.import-row[data-status=excluded]').count(), 1);
  // Il giro interno dell'Excel: escluso, oppure ignorato se il portafoglio lo chiede.
  assert.match(await page.locator('.import-row[data-status=excluded]').innerText(), /Giro interno fra depositi/);
  await (await importMenuItem(page, 'Ignora i giri interni fra depositi')).click();
  await page.locator('.import-row[data-status=ignored]').waitFor();
  assert.equal(await page.locator('.import-row[data-status=excluded]').count(), 0);
  await page.getByRole('button', { name: /^Ignorate 1/ }).waitFor();
  assert.equal(await page.getByText(/riga esclusa/).count(), 0, "L'avviso sulle escluse resta con il giro ignorato");
  assert.equal((await api('GET', `/portfolios/${portfolio.id}/import-settings`)).ignore_internal_transfers, true);
  await (await importMenuItem(page, 'Mostra i giri interni fra le escluse')).click();
  await page.locator('.import-row[data-status=excluded]').waitFor();
  await page.getByRole('button', { name: /^Tutte / }).click();
  const batch = new URL(page.url()).searchParams.get('batch');
  assert(batch);
  await page.reload();
  await page.locator('.import-row').first().waitFor();
  // L'elenco degli ISIN senza scheda, con copia e creazione che torna alla bozza.
  const missingList = page.locator('.import-missing');
  assert.match(await missingList.locator('summary').innerText(), /Schede mancanti · 1 ISIN in 1 riga/);
  const missingItem = missingList.locator('tr[data-isin=ZZ0000000000]');
  assert.equal(await missingList.locator('tbody tr').count(), 1);
  const createHref = new URL(await missingItem.getByRole('link', { name: 'Crea la scheda' }).getAttribute('href'), base);
  assert.equal(createHref.searchParams.get('isin'), 'ZZ0000000000');
  assert.equal(createHref.searchParams.get('returnTo'), `/portfolios/real/${portfolio.id}/imports?batch=${batch}`);
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: base });
  await missingList.getByRole('button', { name: 'Copia tutti gli ISIN' }).click();
  await missingList.getByRole('button', { name: 'ISIN copiati' }).waitFor();
  assert.equal(await page.evaluate(() => navigator.clipboard.readText()), 'ZZ0000000000');
  // Scheda guidata con ritorno alla stessa bozza, nessun download esterno.
  const missing = page.locator('.import-row[data-status=incomplete]');
  await missing.getByRole('button', { name: 'Controlla / completa' }).click();
  // L'ISIN si copia dal riepilogo del documento, senza aprire o chiudere la riga.
  const isinLine = missing.locator('.import-isin');
  assert.match(await isinLine.innerText(), /ZZ0000000000/);
  await isinLine.getByRole('button', { name: 'Copia' }).click();
  await isinLine.getByRole('button', { name: 'Copiato' }).waitFor();
  assert.equal(await page.evaluate(() => navigator.clipboard.readText()), 'ZZ0000000000');
  // Sul Raspberry (http://IP) navigator.clipboard non esiste: la copia ripiega su execCommand.
  await page.evaluate(async () => {
    window.__clipboard = navigator.clipboard;
    await window.__clipboard.writeText('');
    Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true });
  });
  await missing.getByRole('button', { name: 'Chiudi dettagli' }).click();
  await missing.getByRole('button', { name: 'Controlla / completa' }).click();
  await isinLine.getByRole('button', { name: 'Copia' }).click();
  await isinLine.getByRole('button', { name: 'Copiato' }).waitFor();
  assert.equal(await page.evaluate(() => window.__clipboard.readText()), 'ZZ0000000000');
  await page.evaluate(() => { Object.defineProperty(navigator, 'clipboard', { value: window.__clipboard, configurable: true }); });
  await missing.getByRole('link', { name: /Crea la scheda/ }).click();
  await page.getByRole('link', { name: 'Torna all’importazione' }).click();
  await page.locator('.import-row[data-status=ready]').first().waitFor();
  const first = page.locator('.import-row[data-status=ready]').first();
  await first.getByRole('button', { name: 'Controlla / completa' }).click();
  // Opening advanced withholding and saving a note must not confirm a zero tax.
  const advanced = first.locator('.withholding-fields');
  assert.equal(await advanced.evaluate(el => el.open), false);
  await advanced.locator('summary').click();
  await first.getByLabel('Nota', { exact: true }).fill('Nota senza modifica fiscale');
  const savedNote = page.waitForResponse(r => r.url().includes('/import-rows/') && r.request().method() === 'PATCH');
  await first.getByRole('button', { name: 'Salva correzioni e ricontrolla', exact: true }).click();
  assert((await savedNote).ok());
  const afterNote = (await api('GET', `/imports/${batch}`)).rows.find(r => r.payload.note === 'Nota senza modifica fiscale');
  assert(afterNote && afterNote.payload.tax_source !== 'manual', 'La nota non conferma una ritenuta zero');
  await first.getByRole('button', { name: 'Controlla / completa' }).click();
  for (const theme of themes(['light','dark'])) {
    await page.evaluate(theme => { localStorage.setItem('analisi-tema', theme); document.documentElement.dataset.theme=theme; }, theme);
    for (const width of widths([1440,375,320])) {
      await page.setViewportSize({ width, height: 1000 });
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `Overflow import ${width}/${theme}`);
      await page.screenshot({ path: join(out, `imports-${width}-${theme}.png`), fullPage: true });
    }
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.evaluate(() => { localStorage.setItem('analisi-tema','light'); document.documentElement.dataset.theme='light'; });
  await first.getByRole('button', { name: 'Chiudi dettagli' }).click();
  await page.getByRole('button', { name: 'Seleziona le pronte' }).click();
  await page.getByRole('button', { name: 'Registra 2 operazioni' }).click();
  const committed = page.waitForResponse(r => r.url().endsWith(`/imports/${batch}/commit`) && r.request().method()==='POST');
  await page.getByRole('alertdialog').getByRole('button', { name: 'Registra operazioni', exact: true }).click();
  const result=await committed;assert(result.ok(),await result.text());
  assert.equal(await page.locator('.import-row[data-status=imported]').count(),0);
  await page.getByRole('button',{name:/^Tutte /}).click();
  await page.locator('.import-row[data-status=imported]').first().waitFor();
  assert.equal((await api('GET',txPath)).total,2);
  assert.equal((await api('GET',`/accounts/${account.id}`)).balance,7019.74);
  for (const direction of ['undo','redo']) {
    const response=page.waitForResponse(r => r.url().endsWith('/history/'+direction));
    await page.locator('header.app-header').getByRole('button',{ name: direction==='undo' ? /^Annulla:/ : /^Ripeti:/ }).click();
    assert((await response).ok());
    await page.locator(`.import-row[data-status=${direction==='undo'?'ready':'imported'}]`).first().waitFor();
    assert.equal((await api('GET',txPath)).total,direction==='undo'?0:2);
  }
  // Ricaricare lo stesso documento non aggiunge righe né operazioni.
  const uploaded=page.waitForResponse(r => r.url().endsWith(`/portfolios/${portfolio.id}/imports`) && r.request().method()==='POST');
  await chooseFiles(file);assert((await uploaded).ok());
  await page.getByText(/storico-anonimo.xlsx: già presente/).waitFor();
  assert.equal((await api('GET',txPath)).total,2);
  // PDF successivo: confronto e aggiornamento dell'identità esistente.
  await page.waitForFunction(() => !document.querySelector('input[type=file]').disabled);
  await chooseFiles({ name:'contabile-anonima.pdf',mimeType:'application/pdf',buffer:Buffer.from(documents.pdf,'base64') });
  const duplicate=page.locator('.import-row[data-status=integration]');await duplicate.waitFor();
  await duplicate.getByRole('button',{name:'Controlla / completa'}).click();
  const old=(await api('GET',txPath)).results.find(r => r.trade_date==='2025-05-07');
  assert.equal(await duplicate.locator('.import-comparison-choices button[aria-pressed=true]').getAttribute('data-transaction-id'), old.id);
  await duplicate.locator('.import-source-comparison').waitFor();
  await page.screenshot({path:join(out,'imports-confronto.png'),fullPage:true});
  // Il PDF della riga si apre accanto, alla sua pagina, senza bloccare la pagina.
  await duplicate.getByRole('button',{name:'Vedi il documento',exact:true}).click();
  const viewer=page.getByRole('complementary',{name:'Documento contabile-anonima.pdf'});
  await viewer.waitFor();
  const viewerSrc=await viewer.locator('iframe').getAttribute('src');
  assert.match(viewerSrc,/\/api\/import-documents\/[^/?]+\?inline=true#page=1$/);
  const inline=await page.request.get(base+viewerSrc.split('#')[0]);
  assert.equal(inline.headers()['content-type'],'application/pdf');
  assert(await page.locator('.broker-import-page.has-viewer').count());
  await page.screenshot({path:join(out,'imports-documento.png')});
  await viewer.getByRole('button',{name:'Chiudi il documento'}).click();
  assert.equal(await viewer.count(),0);
  // L'elenco dei documenti si compatta su una riga e ricorda la scelta.
  const docsToggle=page.getByRole('button',{name:/^Documenti della bozza/});
  assert.equal(await docsToggle.getAttribute('aria-expanded'),'true');
  await docsToggle.click();
  assert.equal(await page.locator('#import-doc-items').isVisible(),false);
  assert.match(await docsToggle.innerText(),/2 documenti/);
  await docsToggle.click();
  await page.locator('#import-doc-items').waitFor();
  await duplicate.getByRole('button',{name:'Usa i dati di questo documento',exact:true}).click();
  await page.locator('.import-row[data-status=integration]').waitFor();
  await page.getByRole('button',{name:'Seleziona le pronte'}).click();
  await page.getByRole('button',{name:/^Registra 1 operazion/}).click();
  const update=page.waitForResponse(r => r.url().endsWith(`/imports/${batch}/commit`));
  await page.getByRole('alertdialog').getByRole('button',{name:'Registra operazioni',exact:true}).click();
  assert((await update).ok());
  assert.equal((await api('GET',txPath)).total,2);
  assert((await api('GET',txPath)).results.some(r=>r.id===old.id));
  await (await importMenuItem(page,'Svuota i miei documenti')).click();
  const cleared=page.waitForResponse(r=>r.url().endsWith('/api/import-documents') && r.request().method()==='DELETE');
  await page.getByRole('alertdialog').getByRole('button',{name:'Elimina file',exact:true}).click();
  assert((await cleared).ok());
  await page.getByText(/storico-anonimo.xlsx · file non più disponibile/).waitFor();
  assert.equal((await api('GET',txPath)).total,2);
  // Start with an empty workspace; a repeated file must not steal the destination.
  await page.getByRole('button',{name:'Nuova importazione',exact:true}).click();
  assert.equal(new URL(page.url()).searchParams.get('batch'),null);
  assert.equal(await page.locator('.import-row').count(),0);
  await page.screenshot({path:join(out,'imports-nuova.png'),fullPage:true});
  await chooseFiles([file,{name:'cumulativo.xlsx',mimeType:file.mimeType,buffer:Buffer.from(documents.cumulative,'base64')}]);
  await page.locator('.import-row[data-status=ready]').waitFor();
  const nextBatch=new URL(page.url()).searchParams.get('batch');assert(nextBatch && nextBatch!==batch);
  await page.getByRole('button',{name:/Apri importazione precedente/}).waitFor();
  assert.equal(await page.locator('.import-row[data-status=already_recorded]').count(),0);
  const nextPreview=await api('GET',`/imports/${nextBatch}`);
  assert.deepEqual(nextPreview.rows.map(r=>r.status),['already_recorded','ready']);
  assert.equal((await api('GET',`/imports/${batch}`)).rows.length,5);
  await page.getByRole('button',{name:/^Già registrate /}).click();
  await page.locator('.import-row[data-status=already_recorded]').waitFor();
  await page.getByRole('button',{name:/^Da lavorare /}).click();
  await page.locator('.import-row[data-status=ready]').waitFor();
  await page.screenshot({path:join(out,'imports-incrementale.png'),fullPage:true});
  // An unreadable page remains visible and links to its structured diagnostic event.
  await chooseFiles({name:'non-riconosciuto.pdf',mimeType:'application/pdf',buffer:Buffer.from(documents.bad,'base64')});
  const failedRow=page.locator('.import-row[data-status=incomplete]');await failedRow.waitFor();
  assert(!(await failedRow.innerText()).includes('Seleziona o crea una scheda strumento in EUR'));
  await failedRow.getByRole('button',{name:'Controlla / completa'}).click();
  await failedRow.getByRole('link',{name:'Apri diagnostica'}).click();
  await page.locator('.diagnostics-event').first().waitFor();
  await page.getByLabel('Categoria',{exact:true}).selectOption('imports');
  await page.getByText('Lettura pagina PDF',{exact:true}).waitFor();
  await page.screenshot({path:join(out,'diagnostics-import-pdf.png'),fullPage:true});
  const report=await api('GET',`/admin/diagnostics/export?reference=${new URL(page.url()).searchParams.get('reference')}&category=imports`);
  assert(report.events.some(e=>e.error_code==='pdf_model_unknown'));
  assert(!JSON.stringify(report).includes('PRIVATE-PDF-CONTENT'));
  // Browser collection is active without detailed debug and without console scraping.
  const telemetry=page.waitForResponse(r=>r.url().endsWith('/diagnostics/client-events') && r.request().method()==='POST');
  await page.evaluate(()=>window.dispatchEvent(new ErrorEvent('error',{error:new TypeError('PRIVATE-BROWSER-CONTENT')})));
  assert.equal((await telemetry).status(),204);
  const browserEvents=await api('GET','/admin/diagnostics/events?category=browser');
  assert(browserEvents.events.some(e=>e.event==='client.exception'));
  assert(!JSON.stringify(browserEvents).includes('PRIVATE-BROWSER-CONTENT'));
  // Conflicting files require an explicit choice; resolving keeps one transaction.
  const conflictPortfolio=await api('POST','/portfolios',{name:'Confronto fonti',kind:'real',account_id:account.id});
  await page.goto(`${base}/portfolios/real/${conflictPortfolio.id}/imports`);
  await chooseFiles([
    {name:'discordante.xlsx',mimeType:file.mimeType,buffer:Buffer.from(documents.conflict,'base64')},
    {name:'dettaglio.pdf',mimeType:'application/pdf',buffer:Buffer.from(documents.pdf,'base64')}
  ]);
  const conflictRow=page.locator('.import-row[data-status=incomplete]');await conflictRow.waitFor();
  await conflictRow.getByRole('button',{name:'Controlla / completa'}).click();
  await conflictRow.getByText('Le fonti riportano valori diversi',{exact:true}).waitFor();
  await page.screenshot({path:join(out,'imports-conflitto-fonti.png'),fullPage:true});
  await conflictRow.getByRole('button',{name:'Usa i dati di questo documento',exact:true}).first().click();
  await page.locator('.import-row[data-status=ready]').waitFor();
  assert.equal(await page.locator('.import-row').count(),1);
  await page.getByRole('button',{name:'Seleziona le pronte'}).click();
  await page.getByRole('button',{name:/^Registra 1 operazion/}).click();
  const resolved=page.waitForResponse(r=>r.url().includes('/imports/') && r.url().endsWith('/commit'));
  await page.getByRole('alertdialog').getByRole('button',{name:'Registra operazioni',exact:true}).click();
  assert((await resolved).ok());
  assert.equal((await api('GET',`/portfolios/${conflictPortfolio.id}/transactions`)).total,1);
  // Clearing this portfolio's workspaces preserves financial records and history.
  const keptTransactions=await api('GET',`/portfolios/${conflictPortfolio.id}/transactions`);
  const keptBalance=(await api('GET',`/accounts/${account.id}`)).balance;
  const otherBatches=await api('GET',`/portfolios/${portfolio.id}/imports`);
  await page.getByRole('button',{name:'Nuova importazione',exact:true}).click();
  await page.waitForURL(url=>!url.searchParams.has('batch'));
  await page.locator('.import-row').first().waitFor({state:'hidden'});
  await chooseFiles({name:'bozza.xlsx',mimeType:file.mimeType,buffer:Buffer.from(documents.cumulative,'base64')});
  const editable=page.locator('.import-row[data-status=ready]');await editable.waitFor();
  await editable.getByRole('button',{name:'Controlla / completa'}).click();
  await editable.getByLabel('Nota',{exact:true}).fill('Modifica non salvata');
  // Delete just the open draft: cancel/failure retain edits; success preserves
  // other batches and transactions and allows the same document to be read again.
  const draftBatch=new URL(page.url()).searchParams.get('batch');
  assert(draftBatch, 'La nuova bozza deve avere una destinazione propria');
  assert.equal((await api('GET',`/portfolios/${conflictPortfolio.id}/imports`)).length,2);
  const deleteUrl=`**/api/imports/${draftBatch}`;
  await (await importMenuItem(page,'Elimina questa bozza')).click();
  let draftDialog=page.getByRole('alertdialog');
  assert((await draftDialog.innerText()).includes('bozza.xlsx'));
  assert((await draftDialog.innerText()).includes('modifiche non salvate'));
  await draftDialog.getByRole('button',{name:'Annulla',exact:true}).click();
  assert.equal(await editable.locator('textarea').inputValue(),'Modifica non salvata');
  await page.route(deleteUrl, async route => {
    if (route.request().method()==='DELETE') await route.fulfill({status:500,contentType:'application/json',body:JSON.stringify({detail:'Errore simulato eliminazione bozza'})});
    else await route.continue();
  });
  await (await importMenuItem(page,'Elimina questa bozza')).click();
  await page.getByRole('alertdialog').getByRole('button',{name:'Elimina bozza',exact:true}).click();
  await page.getByRole('alert').filter({hasText:'Errore simulato eliminazione bozza'}).waitFor();
  assert.equal(await editable.locator('textarea').inputValue(),'Modifica non salvata');
  await page.unroute(deleteUrl);
  await (await importMenuItem(page,'Elimina questa bozza')).click();
  draftDialog=page.getByRole('alertdialog');
  for (const theme of themes(['light','dark'])) {
    await page.evaluate(theme => { localStorage.setItem('analisi-tema',theme); document.documentElement.dataset.theme=theme; },theme);
    for (const width of widths([1440,320])) {
      await page.setViewportSize({width,height:1000});
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
      await page.screenshot({path:join(out,`imports-elimina-bozza-${width}-${theme}.png`),fullPage:true});
    }
  }
  const deleting=page.waitForResponse(r=>r.url().endsWith(`/imports/${draftBatch}`) && r.request().method()==='DELETE');
  await draftDialog.getByRole('button',{name:'Elimina bozza',exact:true}).click();
  assert((await deleting).ok());
  await page.getByText('Bozza eliminata. Le transazioni registrate sono state conservate.',{exact:true}).waitFor();
  await page.waitForURL(url=>!url.searchParams.has('batch'));
  assert(await (await importMenuItem(page,'Elimina questa bozza')).isDisabled());
  await closeMenu(page);
  assert.equal((await api('GET',`/portfolios/${conflictPortfolio.id}/imports`)).length,1);
  assert.deepEqual(await api('GET',`/portfolios/${conflictPortfolio.id}/transactions`),keptTransactions);
  assert.equal((await api('GET',`/accounts/${account.id}`)).balance,keptBalance);
  assert.deepEqual(await api('GET',`/portfolios/${portfolio.id}/imports`),otherBatches);
  await page.reload();
  await chooseFiles({name:'bozza.xlsx',mimeType:file.mimeType,buffer:Buffer.from(documents.cumulative,'base64')});
  await editable.waitFor();
  assert.notEqual(new URL(page.url()).searchParams.get('batch'),draftBatch);
  await page.setViewportSize({width:1440,height:1000});
  await page.evaluate(()=>{localStorage.setItem('analisi-tema','light');document.documentElement.dataset.theme='light';});
  await editable.getByRole('button',{name:'Controlla / completa'}).click();
  await editable.getByLabel('Nota',{exact:true}).fill('Modifica non salvata');
  await (await importMenuItem(page,'Svuota tutte le importazioni')).click();
  let dialog=page.getByRole('alertdialog');
  assert((await dialog.innerText()).includes('Confronto fonti'));
  assert((await dialog.innerText()).includes('modifiche non salvate'));
  await dialog.getByRole('button',{name:'Annulla',exact:true}).click();
  assert.equal(await editable.locator('textarea').inputValue(),'Modifica non salvata');
  assert.equal((await api('GET',`/portfolios/${conflictPortfolio.id}/imports`)).length,2);
  await (await importMenuItem(page,'Svuota tutte le importazioni')).click();
  dialog=page.getByRole('alertdialog');
  await page.setViewportSize({width:MOBILE?375:1440,height:1000});
  await page.screenshot({path:join(out,'imports-svuota-conferma.png'),fullPage:true});
  const clearing=page.waitForResponse(r=>r.url().endsWith(`/portfolios/${conflictPortfolio.id}/imports`) && r.request().method()==='DELETE');
  await dialog.getByRole('button',{name:'Svuota importazioni',exact:true}).click();
  assert((await clearing).ok());
  await page.getByText('Eliminate 2 importazioni. Le transazioni registrate sono state conservate.',{exact:true}).waitFor();
  assert.equal(await page.locator('.import-row').count(),0);
  assert.equal(new URL(page.url()).searchParams.get('batch'),null);
  await page.getByRole('button',{name:/^Importazioni precedenti/}).click();
  await page.getByRole('dialog',{name:'Importazioni precedenti'}).getByText('Nessuna importazione per questo portafoglio.').waitFor();
  await page.keyboard.press('Escape');
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
  await page.screenshot({path:join(out,'imports-svuotate.png'),fullPage:true});
  assert.deepEqual(await api('GET',`/portfolios/${conflictPortfolio.id}/transactions`),keptTransactions);
  assert.equal((await api('GET',`/accounts/${account.id}`)).balance,keptBalance);
  assert.deepEqual(await api('GET',`/portfolios/${portfolio.id}/imports`),otherBatches);
  await page.reload();
  await page.getByRole('button',{name:'Nuova importazione',exact:true}).waitFor();
  assert(await (await importMenuItem(page,'Svuota tutte le importazioni')).isDisabled());
  await closeMenu(page);
  await page.setViewportSize({width:1440,height:1000});
  for (const direction of ['undo','redo']) {
    const response=page.waitForResponse(r=>r.url().endsWith('/history/'+direction));
    await page.locator('header.app-header').getByRole('button',{name:direction==='undo'?/^Annulla:/:/^Ripeti:/}).click();
    assert((await response).ok());
    assert.equal((await api('GET',`/portfolios/${conflictPortfolio.id}/transactions`)).total,direction==='undo'?0:1);
    assert.deepEqual(await api('GET',`/portfolios/${conflictPortfolio.id}/imports`),[]);
  }
  console.log('E2E importazione OK: bozze, campi, mobile/temi, conferma, undo/redo, duplicati, PDF e allegati.');
  await checkImportOrders({ page, api, base, out });
  await checkImportReview({ page, api, base, out });
  await checkImportParts({ page, api, base, out });
  await checkImportSelection({ page, api, base, out });
  await checkImportRowDelete({ page, api, base, out });
}
