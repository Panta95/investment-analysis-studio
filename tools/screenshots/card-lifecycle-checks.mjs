import assert from 'node:assert/strict';
import { join } from 'node:path';
import { themes, widths } from './coverage.mjs';

export async function checkCardLifecycle({page, context, api, base, out}) {
  const create = (ticker, market) => api('POST','/cards',{
    primary_identifier:'GB00BLD4ZL17', primary_identifier_type:'isin', isin:'GB00BLD4ZL17',
    instrument_type:'etf', name:`Listing prova ${ticker}`, currency:'EUR',
    yahoo_symbol:ticker, exchange:market, status:'active', morningstar_item_range:0,
    allow_additional_listing:true
  });
  const source=await create('LIFECYCLE.DE','XETRA');
  const target=await create('LIFECYCLE.AS','AMSTERDAM');
  const removable=await create('LIFECYCLE.PA','PARIS');
  const model=await api('POST','/portfolios',{name:'Modello di prova listing',kind:'portfolio',positions:[
    {card_id:source.id,shares:3,enabled:false},{card_id:target.id,shares:4,enabled:false}
  ]});
  const deletionModel=await api('POST','/portfolios',{name:'Modello con posizione zero',kind:'portfolio',positions:[{card_id:removable.id,shares:0,enabled:false}]});
  // Gli utilizzi bloccano l'eliminazione in fondo all'Anagrafica; la sostituzione
  // parte dalla tabella degli altri listing e si apre nel pannello laterale.
  await page.goto(`${base}/instruments/${source.id}?view=details`);
  await page.locator('.details-danger').getByText(/1 portafoglio modello/).waitFor();
  const listings=page.locator('section.card').filter({has:page.getByRole('heading',{name:'Altri listing dello stesso ISIN'})});
  await listings.getByRole('row').filter({hasText:'AMSTERDAM'}).getByRole('link',{name:'Apri'}).waitFor();
  await listings.getByRole('button',{name:'Sostituisci nei miei utilizzi',exact:true}).click();
  const panel=page.locator('dialog.side-panel');
  await panel.getByLabel('Listing di destinazione').selectOption(target.id);
  await panel.getByText(/Passano a/).waitFor();
  for (const width of widths([1440,375,320])) {
    await page.setViewportSize({width,height:1000});
    for (const theme of themes(['light','dark'])) {
      await page.evaluate(value => {document.documentElement.dataset.theme=value;},theme);
      await panel.screenshot({path:join(out,`listing-preview-${width}-${theme}.png`)});
    }
  }
  await panel.getByRole('button',{name:'Conferma sostituzione',exact:true}).click();
  await page.waitForURL(`**/instruments/${target.id}`);
  let saved=await api('GET',`/portfolios/${model.id}`);
  assert.equal(saved.positions.length,1); assert.equal(saved.positions[0].shares,7); assert.equal(saved.positions[0].enabled,false);
  const history=await api('GET','/history');
  assert.equal(history.undo_action.kind,'listing_replacement');
  const undo=await context.request.post(`${base}/api/history/undo`,{headers:{'Idempotency-Key':'e2e-listing-undo'},data:{expected_revision:history.revision,action_id:history.undo_action.id}});
  assert(undo.ok(),await undo.text());
  saved=await api('GET',`/portfolios/${model.id}`); assert.equal(saved.positions.length,2);
  await page.goto(`${base}/instruments/${removable.id}`);
  // Elimina sta nel menu ⋯ della testata.
  const deleteCard=async()=>{await page.getByRole('button',{name:'Altre azioni sulla scheda',exact:true}).click();await page.getByRole('menuitem',{name:'Elimina scheda'}).click();};
  await deleteCard();
  const dialog=page.getByRole('alertdialog');
  await dialog.getByText('Modello con posizione zero',{exact:true}).waitFor();
  await dialog.screenshot({path:join(out,'listing-delete-mobile.png')});
  await dialog.getByRole('button',{name:'Annulla',exact:true}).click();
  assert.equal((await api('GET',`/portfolios/${deletionModel.id}`)).positions.length,1);
  await deleteCard();
  await dialog.getByRole('button',{name:'Elimina scheda e collegamenti',exact:true}).click();
  await page.waitForURL('**/instruments');
  assert.equal((await api('GET',`/portfolios/${deletionModel.id}`)).positions.length,0);
  await page.setViewportSize({width:1440,height:1000});
  await page.evaluate(() => {delete document.documentElement.dataset.theme;});
  console.log('Listing: utilizzi, posizione disabilitata, anteprima, unione, undo, cancellazione confermata e layout OK.');
}
