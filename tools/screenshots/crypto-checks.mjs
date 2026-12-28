import assert from 'node:assert/strict';
import { join } from 'node:path';

// Sezione Cripto, giri C1–C5: invisibile finché l'interruttore è spento, poi
// anagrafica dalla ricerca, controllo delle due serie, venue manuale con i
// saldi, wallet letti dalla catena, exchange con una chiave in sola lettura,
// verifiche, valore e andamento nella Panoramica, blocco nel Patrimonio, una
// venue manuale collegata a un indirizzo Cosmos (C2b). CoinGecko, Yahoo, la catena e Bybit EU
// sono quelli finti di serve_fixture.py (BTC 60.000 $, ETH 3.000 $, cambio 0,9;
// il controllo di ETH diverge del 10%; l'xpub dei vettori di BIP84 ha 0,25 BTC,
// ogni indirizzo EVM 1 ETH, 100 USDC e un token di spam; Bybit 0,1 BTC, 50 € e
// 3 «XYZ», con la chiave che scade fra 10 giorni). Lascia la fixture com'era.

// Vettori di prova di BIP84: pubblici, di nessuno.
const ZPUB = 'zpub6rFR7y4Q2AijBEqTUquhVz398htDFrtymD9xYYfG1m4wAcvPhXNfE3EfH1r1ADqtfSdVCToUG868RvUUkgDKf31mGDtKsAYz2oz2AGutZYs';
const EVM = '0x00000000000000000000000000000000000000e2';
const SPAM = '0x00000000000000000000000000000000000005a1';
// Un indirizzo Osmosis costruito per il collaudo: 2 OSMO in serve_fixture.py.
const OSMO = 'osmo1ut3w9chzut3w9chzut3w9chzut3w9chzmt3vvc';
export async function checkCrypto({ page, context, api, base, out }) {
  const me = (await api('GET', '/auth/session')).user;
  const shot = async (file) => {
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    await page.screenshot({ path: join(out, file), fullPage: true });
  };
  const venues = [];
  try {
    // Spenta: nessuna voce di menu, 403 da ogni rotta.
    await page.goto(`${base}/wealth`);
    assert.equal(await page.getByRole('link', { name: 'Cripto', exact: true }).count(), 0, 'Cripto visibile senza interruttore');
    assert.equal((await context.request.get(`${base}/api/crypto/overview`)).status(), 403);

    // L'interruttore nella pagina Utenti accende anche la propria navigazione.
    await page.goto(`${base}/users`);
    await page.getByRole('switch', { name: `Sezione Cripto per ${me.display_name || me.username}` }).click();
    await page.getByRole('link', { name: 'Cripto', exact: true }).click();
    await page.getByRole('heading', { name: 'Per cominciare' }).waitFor();

    // Anagrafica: un asset dalla ricerca, gli altri due dall'API.
    await page.goto(`${base}/crypto/assets`);
    await page.getByRole('searchbox', { name: 'Cerca un asset su CoinGecko' }).fill('bitc');
    const added = page.waitForResponse(r => r.url().endsWith('/api/crypto/assets') && r.request().method() === 'POST');
    await page.getByRole('option', { name: /Bitcoin/ }).click();
    assert((await added).ok(), 'Aggiunta di Bitcoin fallita');
    const btcRow = page.locator('tr[data-asset="BTC"]');
    await btcRow.getByText('BTC-USD').waitFor();
    await btcRow.getByText(/coincide/).waitFor();
    const eth = (await api('POST', '/crypto/assets', { coingecko_id: 'ethereum' })).asset;
    await api('POST', '/crypto/assets', { coingecko_id: 'usd-coin' });
    assert.equal(eth.check.status, 'diverge', `Controllo di ETH: ${eth.check.status}`);
    await page.reload();
    const ethRow = page.locator('tr[data-asset="ETH"]');
    await ethRow.getByText(/diverge/).waitFor();
    await ethRow.click();
    await page.getByRole('heading', { name: /Ethereum \(ETH\) · le due serie a confronto/ }).waitFor();
    await page.locator('.asset-comparison svg').first().waitFor();
    await shot('crypto-assets.png');
    const reviewed = page.waitForResponse(r => r.url().endsWith('/review'));
    await page.getByRole('button', { name: 'Segna come controllato' }).click();
    assert((await reviewed).ok());
    await ethRow.getByText(/controllato/).waitFor();

    // Una venue manuale con due saldi, dal pannello e dalla tabella.
    await page.goto(`${base}/crypto/venues`);
    await page.getByRole('button', { name: 'Aggiungi', exact: true }).click();
    const panel = page.locator('dialog.side-panel');
    await panel.getByRole('button', { name: 'Manuale', exact: true }).click();
    await panel.getByLabel(/^Nome/).fill('Ledger E2E');
    const created = page.waitForResponse(r => r.url().endsWith('/api/crypto/venues') && r.request().method() === 'POST');
    await panel.getByRole('button', { name: 'Crea', exact: true }).click();
    const venue = await (await created).json();
    venues.push(venue);
    await page.getByRole('heading', { name: 'Ledger E2E' }).waitFor();
    for (const [symbol, quantity] of [['BTC', '0,5'], ['ETH', '2']]) {
      await page.getByRole('button', { name: 'Aggiungi un asset' }).click();
      const row = page.locator('.balances-table tbody tr').nth(-2);
      await row.getByLabel('Asset', { exact: true }).selectOption({ label: `${symbol} · ${symbol === 'BTC' ? 'Bitcoin' : 'Ethereum'}` });
      await row.getByLabel(`Quantità di ${symbol}`).fill(quantity);
    }
    const saved = page.waitForResponse(r => r.url().endsWith(`/venues/${venue.id}/balances`));
    await page.getByRole('button', { name: 'Salva i saldi di oggi' }).click();
    assert((await saved).ok(), 'Salvataggio dei saldi fallito');
    // 0,5 x 60.000 $ + 2 x 3.000 $, al cambio 0,9.
    await page.locator('.venue-facts').getByText('32.400,00 €').waitFor();
    await shot('crypto-venues.png');

    // Un wallet Bitcoin dal pannello: xpub, tipo di conto, lettura subito.
    await page.getByRole('button', { name: 'Aggiungi', exact: true }).click();
    await panel.getByLabel(/^Nome/).fill('Ledger · Bitcoin');
    await panel.getByLabel('xpub del conto').fill(ZPUB);
    assert.equal(await panel.getByLabel('Tipo di conto').inputValue(), 'native', 'Un zpub è Native SegWit');
    const walletCreated = page.waitForResponse(r => r.url().endsWith('/api/crypto/venues') && r.request().method() === 'POST');
    const walletRead = page.waitForResponse(r => r.url().endsWith('/api/crypto/balances/read'));
    await panel.getByRole('button', { name: 'Salva e leggi i saldi' }).click();
    venues.push(await (await walletCreated).json());
    assert((await walletRead).ok(), 'Lettura del wallet fallita');
    await page.getByRole('heading', { name: 'Ledger · Bitcoin' }).waitFor();
    // 0,25 BTC a 60.000 $ al cambio 0,9.
    await page.locator('.venue-facts').getByText('13.500,00 €').waitFor();
    await page.getByText('Indirizzi con saldo').waitFor();
    await shot('crypto-wallet-bitcoin.png');

    // Un wallet EVM dall'API, poi le Verifiche: letture e token da riconoscere.
    const evmWallet = await api('POST', '/crypto/venues', {
      name: 'Ledger · EVM', kind: 'wallet', family: 'evm', addresses: [{ value: EVM, networks: ['ethereum', 'base'] }],
    });
    venues.push(evmWallet);

    // Un exchange dal pannello: la chiave che può fare trading si rifiuta,
    // quella in sola lettura si salva cifrata e si legge subito.
    await page.getByRole('button', { name: 'Aggiungi', exact: true }).click();
    await panel.getByRole('button', { name: 'Exchange', exact: true }).click();
    await panel.getByLabel('Chiave API').fill('E2E-TRADE-KEY');
    await panel.getByLabel('Segreto').fill('e2e-segreto');
    await panel.getByRole('button', { name: 'Salva e leggi i saldi' }).click();
    await panel.getByText(/non è in sola lettura/).waitFor();
    assert.equal((await api('GET', '/crypto/venues')).results.length, 3, 'La chiave rifiutata ha creato una venue');
    await panel.getByLabel('Chiave API').fill('E2E-READONLY-KEY');
    const exchangeCreated = page.waitForResponse(r => r.url().endsWith('/api/crypto/venues') && r.request().method() === 'POST');
    const exchangeRead = page.waitForResponse(r => r.url().endsWith('/api/crypto/balances/read'));
    await panel.getByRole('button', { name: 'Salva e leggi i saldi' }).click();
    const exchange = await (await exchangeCreated).json();
    venues.push(exchange);
    assert((await exchangeRead).ok(), "Lettura dell'exchange fallita");
    await page.getByRole('heading', { name: 'Bybit EU' }).waitFor();
    // 0,1 BTC a 60.000 $ al cambio 0,9, più 50 €; «XYZ» resta fuori.
    await page.locator('.venue-facts').getByText('5.450,00 €').waitFor();
    await page.getByText(/La chiave scade tra 10 giorni/).waitFor();
    await page.getByText(/Fuori dal valore perché il ticker non è riconosciuto: XYZ/).waitFor();
    await shot('crypto-exchange.png');
    const reminders = await api('GET', '/reminders');
    assert(reminders.results.some(item => item.kind === 'crypto' && item.venue_id === exchange.id), 'Nessun promemoria per la chiave');
    assert(!JSON.stringify(await api('GET', '/crypto/venues')).includes('e2e-segreto'), 'Il segreto torna indietro');

    const tabs = page.getByRole('navigation', { name: 'Sezioni delle cripto' });
    await tabs.getByRole('link', { name: 'Verifiche', exact: true }).click();
    const allRead = page.waitForResponse(r => r.url().endsWith('/api/crypto/balances/read'));
    await page.getByRole('button', { name: 'Verifica saldi' }).click();
    assert((await allRead).ok(), 'Verifica saldi fallita');
    await page.getByRole('cell', { name: 'Base', exact: true }).waitFor();
    const checks = await api('GET', '/crypto/checks');
    assert.equal(checks.reads.length, 3, `Letture: ${checks.reads.length}`);
    assert(checks.reads.every(row => row.status === 'ok'), 'Una lettura non è riuscita');
    assert.deepEqual(checks.exchanges.map(row => row.status), ['ok']);
    const spam = page.locator('tr', { hasText: 'Visit claim-eth.xyz' });
    await spam.getByText('probabile spam').waitFor();
    await shot('crypto-checks.png');
    const ignored = page.waitForResponse(r => r.url().endsWith('/api/crypto/tokens/ignore'));
    await spam.getByRole('button', { name: 'Ignora' }).click();
    assert((await ignored).ok());
    await spam.waitFor({ state: 'detached' });
    // USDC riconosciuto dal contratto: entra nell'anagrafica e nel valore.
    const usdc = page.locator('tr', { hasText: 'su CoinGecko: usd-coin' });
    const recognized = page.waitForResponse(r => r.url().endsWith('/api/crypto/tokens/recognize'));
    await usdc.getByRole('button', { name: /Riconosci|Aggiungi all'anagrafica/ }).click();
    assert((await recognized).ok(), 'Riconoscimento di USDC fallito');
    await page.getByText('Nessun token da riconoscere.').waitFor();
    // Il ticker «XYZ» di Bybit è USDC: associato, entra nel valore.
    const xyz = page.locator('tr', { hasText: 'XYZ' });
    await xyz.getByLabel('Associa XYZ a un asset').selectOption({ label: 'USDC · USDC' });
    const aliased = page.waitForResponse(r => r.url().endsWith('/api/crypto/aliases'));
    await xyz.getByRole('button', { name: 'Associa', exact: true }).click();
    assert((await aliased).ok(), 'Associazione del ticker fallita');
    await xyz.waitFor({ state: 'detached' });

    // Panoramica: il totale, dove stanno, l'asset aperto venue per venue.
    // 32.400 € a mano, 13.500 € di BTC, 2.700 € di ETH e 90 € di USDC letti
    // dalle catene; 5.400 € di BTC, 50 € e 2,70 € di USDC letti da Bybit.
    await tabs.getByRole('link', { name: 'Panoramica', exact: true }).click();
    await page.locator('.crypto-value').getByText('54.142,70 €').waitFor();
    await page.locator('tr[data-asset="BTC"]').click();
    await page.locator('tr.venue-row').getByText('Ledger E2E').waitFor();
    const overview = await api('GET', '/crypto/overview');
    assert.equal(overview.assets_priced, 4);
    assert(Math.abs(overview.custody.self - 48690) < 0.01, `Autocustodia: ${overview.custody.self}`);
    assert(Math.abs(overview.custody.platform - 5452.7) < 0.01, `Piattaforme: ${overview.custody.platform}`);
    assert.deepEqual(overview.assets.map(row => row.quantity).sort(), ['0.85', '103', '3', '50']);
    // Andamento: un giorno solo di fotografie, e il suo punto è il totale.
    const history = await api('GET', '/crypto/history');
    assert.equal(history.points.length, 1, `Punti dell'andamento: ${history.points.length}`);
    assert(Math.abs(history.points[0].value_eur - overview.total_eur) < 0.011, `Andamento: ${history.points[0].value_eur}`);
    await page.getByText('Un giorno solo finora').waitFor();
    await shot('crypto-overview.png');

    // Operazioni (giro C5): registro vuoto, un provento dal modulo, uno dall'API;
    // in Verifiche la venue manuale torna con il registro, una differenza si
    // spiega senza operazione; l'esportazione reimportata è già tutta presente.
    await tabs.getByRole('link', { name: 'Operazioni', exact: true }).click();
    await page.getByRole('heading', { name: 'Il registro è vuoto' }).waitFor();
    const yesterday = new Date(Date.now() - 86400000);
    const pad = (n) => String(n).padStart(2, '0');
    const atInput = `${yesterday.getFullYear()}-${pad(yesterday.getMonth() + 1)}-${pad(yesterday.getDate())}T10:00`;
    await page.getByRole('button', { name: 'Nuova operazione' }).first().click();
    await panel.getByRole('button', { name: 'Provento', exact: true }).click();
    await panel.getByLabel('Data e ora').fill(atInput);
    await panel.getByLabel('Venue', { exact: true }).selectOption({ label: 'Ledger E2E' });
    await panel.getByLabel('Asset', { exact: true }).selectOption({ label: 'BTC · Bitcoin' });
    await panel.getByLabel('Quantità', { exact: true }).fill('0,5');
    await panel.getByLabel('Valore', { exact: true }).fill('1000');
    const registered = page.waitForResponse(r => r.url().endsWith('/api/crypto/operations') && r.request().method() === 'POST');
    await panel.getByRole('button', { name: 'Registra', exact: true }).click();
    assert((await registered).ok(), 'Registrazione del provento fallita');
    await page.locator('.op-row .leg-in').getByText('+0,5 BTC').waitFor();
    await api('POST', '/crypto/operations', {
      kind: 'reward', subtype: 'staking', at: new Date(Date.now() - 86400000).toISOString(),
      legs: [{ venue_id: venue.id, asset_id: eth.id, quantity: '2', role: 'in' }],
    });
    await page.reload();
    await page.locator('.op-row').first().click();
    await page.locator('.op-detail').getByText('Rilevanza fiscale').waitFor();
    await shot('crypto-operations.png');

    await tabs.getByRole('link', { name: 'Verifiche', exact: true }).click();
    const card = page.locator('#letto-atteso');
    await card.getByText(/2 tornano/).waitFor();
    const reconcile = await api('GET', '/crypto/reconcile');
    assert(reconcile.rows.filter(row => row.venue_name === 'Ledger E2E').every(row => row.status === 'ok'), 'Ledger E2E non torna');
    const euroRow = card.locator('tr', { hasText: 'Bybit EU' }).filter({ hasText: 'EUR' });
    await euroRow.getByRole('button', { name: 'Spiega' }).click();
    await panel.getByText('Spiegata, senza operazione').click();
    await panel.getByRole('textbox').fill('Euro mai registrati: prova E2E');
    const explained = page.waitForResponse(r => r.url().endsWith('/api/crypto/reconcile/explain'));
    await panel.getByRole('button', { name: 'Salva la nota' }).click();
    assert((await explained).ok(), 'Spiegazione fallita');
    await card.getByText(/1 spiegata/).waitFor();
    await shot('crypto-reconcile.png');

    const exported = await (await context.request.get(`${base}/api/crypto/export`)).json();
    assert.equal(exported.format, 'crypto-registry/1');
    assert.equal(exported.operations.length, 2);
    assert(!JSON.stringify(exported).includes(EVM), "Un indirizzo nell'esportazione");
    await page.goto(`${base}/crypto/operations/import`);
    await page.locator('input[type="file"]').setInputFiles({ name: 'registro.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(exported)) });
    await page.getByText('Già presenti').waitFor();
    const draft = (await api('GET', '/crypto/imports')).results.find(batch => batch.status === 'draft');
    assert.equal((await api('GET', `/crypto/imports/${draft.id}`)).draft.counts.same, 2, 'Il ritorno non è tutto presente');
    await shot('crypto-import.png');
    await api('DELETE', `/crypto/imports/${draft.id}`);

    // Fisco (giro C7): gli anni dal registro, il controllo del costo, gli strati
    // con il valore di oggi, il pannello di un asset e il dettaglio dell'anno.
    await tabs.getByRole('link', { name: 'Fisco', exact: true }).click();
    const year = String(yesterday.getFullYear());
    const years = page.locator('.ctax-years-table');
    await years.getByText(year, { exact: true }).waitFor();
    await page.getByText('torna al centesimo').waitFor();
    const tax = await api('GET', '/crypto/tax');
    assert.equal(tax.check.difference_eur, 0, 'Il controllo del costo non torna');
    const btcLots = tax.assets.find(row => row.asset.symbol === 'BTC');
    assert.equal(btcLots.cost_eur, 1000, 'Costo degli strati di BTC');
    assert.equal(btcLots.match, 'ok', 'Strati e registro di BTC');
    // Rettifica di costo (M14): il costo cambia, le quantità no.
    await api('POST', '/crypto/operations', {
      kind: 'adjustment', subtype: 'cost', at: new Date(Date.now() - 3600000).toISOString(), reason: 'prova E2E',
      legs: [{ venue_id: venue.id, asset_id: btcLots.asset.id, quantity: '0', role: 'in', cost_eur: '50' }],
    });
    const adjusted = await api('GET', `/crypto/tax/cost?asset_id=${btcLots.asset.id}&at=${encodeURIComponent(new Date().toISOString())}`);
    assert.equal(adjusted.cost_eur, 1050, 'Rettifica di costo di BTC');
    assert.equal(adjusted.quantity, btcLots.quantity, 'La rettifica di costo ha cambiato la quantità');
    await shot('crypto-tax-years.png');
    await page.getByRole('group', { name: 'Vista' }).getByRole('button', { name: 'Strati', exact: true }).click();
    const btcLotsRow = page.locator('.ctax-lots-table tr[data-asset="BTC"]');
    await btcLotsRow.getByText('torna').waitFor();
    await btcLotsRow.click();
    await panel.locator('.ctax-lot-table').getByText(/nato da: Provento/).waitFor();
    await panel.locator('.ctax-lot-table').getByText(/rettificato da: rettifica di costo/).waitFor();
    await shot('crypto-tax-lots.png');
    await panel.getByRole('button', { name: 'Chiudi' }).click();
    await page.getByRole('group', { name: 'Vista' }).getByRole('button', { name: 'Anni', exact: true }).click();
    await years.locator('tr', { hasText: year }).click();
    await page.getByRole('heading', { name: 'Proventi' }).waitFor();
    await page.locator('.ctax-stack').getByRole('cell', { name: /^Staking/ }).waitFor();
    // Giro C8: il prospetto per contenitore, stima dell'anno in corso; l'anno si
    // chiude solo dal 1° gennaio dopo; il CSV per il commercialista.
    const prospectus = page.locator('.cvt-table');
    await prospectus.locator('tfoot').getByText('Totale').waitFor();
    assert(await page.getByText('aperto · stima a oggi').count() > 0, 'Anno in corso senza la stima');
    assert(await page.getByRole('button', { name: /Chiudi l.anno/ }).isDisabled(), 'Anno in corso chiudibile');
    const detail = await api('GET', `/crypto/tax/years/${year}`);
    assert(detail.prospectus.estimate && detail.prospectus.rows.length > 0, 'Prospetto senza righe');
    const csv = await context.request.get(`${base}/api/crypto/tax/years/${year}/export`);
    assert.equal(csv.status(), 200);
    assert((await csv.text()).includes('imposta sul valore,'), 'CSV senza il prospetto');
    await shot('crypto-tax-year.png');

    // Patrimonio: il blocco «Cripto» entra nel totale, l'interruttore lo toglie.
    const withCrypto = await api('GET', '/wealth/overview');
    const withoutCrypto = await api('GET', '/wealth/overview?include_crypto=false');
    assert(Math.abs(withCrypto.total_wealth - withoutCrypto.total_wealth - 54142.7) < 0.011,
      `Patrimonio: ${withCrypto.total_wealth} contro ${withoutCrypto.total_wealth}`);
    assert.equal(withoutCrypto.crypto.included, false);
    assert.equal((await api('GET', '/wealth/overview?include_accounts=false')).crypto, null, 'Cripto nei soli investimenti');
    await page.goto(`${base}/wealth`);
    await page.getByRole('group', { name: 'Vista della panoramica' }).getByRole('button', { name: 'Patrimonio completo', exact: true }).click();
    const block = page.locator('.wealth-crypto');
    await block.getByText('54.142,70 €').waitFor();
    await page.locator('.wealth-bottom').getByText('Cripto', { exact: true }).waitFor();
    await shot('crypto-wealth.png');
    await page.getByRole('switch', { name: 'Con le cripto' }).click();
    await block.getByText('Fuori dal totale').waitFor();
    assert.equal(await page.locator('.wealth-bottom').getByText('Cripto', { exact: true }).count(), 0, 'Cripto nella ciambella da spente');

    // Giro C2b: una venue manuale «Osmosis» si collega a un indirizzo Cosmos e
    // diventa un wallet; la catena viene dal prefisso, le altre catene con la
    // stessa chiave si propongono (qui sono conti vuoti, non spuntati).
    const osmosis = await api('POST', '/crypto/venues', { name: 'Osmosis', kind: 'manual', custody: 'self' });
    venues.push(osmosis);
    await page.goto(`${base}/crypto/venues?venue=${osmosis.id}`);
    await page.getByRole('button', { name: 'Altre azioni su Osmosis' }).click();
    await page.getByRole('menuitem', { name: /Collega un indirizzo/ }).click();
    await panel.getByRole('heading', { name: 'Collega un indirizzo a Osmosis' }).waitFor();
    await panel.getByRole('textbox', { name: /^Indirizzo/ }).fill(OSMO);
    await panel.getByText(/dal prefisso/).waitFor();
    await panel.getByText('Stessa chiave, altre catene').waitFor();
    assert(!(await panel.getByRole('checkbox').first().isChecked()), 'Un conto vuoto proposto già spuntato');
    await shot('crypto-link.png');
    const linkedRead = page.waitForResponse(r => r.url().endsWith('/api/crypto/balances/read'));
    await panel.getByRole('button', { name: 'Collega e leggi i saldi' }).click();
    assert((await linkedRead).ok(), 'Lettura di Osmosis fallita');
    await page.getByText('Wallet · Cosmos').waitFor();
    // 2 OSMO a 0,5 $ al cambio 0,9.
    await page.locator('.venue-facts').getByText('0,90 €').waitFor();
    await page.getByText('moneta della catena').waitFor();
    await shot('crypto-wallet-cosmos.png');
    const linked = (await api('GET', '/crypto/venues')).results.find(v => v.id === osmosis.id);
    assert.equal(linked.kind, 'wallet');
    assert.deepEqual(linked.addresses.map(a => [a.family, a.networks[0]]), [['cosmos', 'osmosis']]);
  } finally {
    await page.evaluate(() => {
      for (const key of Object.keys(localStorage)) {
        if (key.startsWith('wealth-mode:') || key.startsWith('wealth-crypto:')) localStorage.removeItem(key);
      }
    }).catch(() => null);
    await api('POST', '/crypto/tokens/ignore', { network: 'ethereum', contract: SPAM, ignored: false }).catch(() => null);
    for (const operation of (await api('GET', '/crypto/operations?limit=500').catch(() => ({ results: [] }))).results) {
      await api('DELETE', `/crypto/operations/${operation.id}`);
    }
    for (const venue of venues) await api('DELETE', `/crypto/venues/${venue.id}`);
    for (const asset of (await api('GET', '/crypto/assets').catch(() => ({ results: [] }))).results) {
      await api('DELETE', `/crypto/assets/${asset.id}`);
    }
    await api('PATCH', `/users/${me.id}`, { crypto_enabled: false });
  }
}
