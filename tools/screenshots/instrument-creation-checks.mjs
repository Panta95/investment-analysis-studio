import assert from 'node:assert/strict';
import { join } from 'node:path';
import { themes, widths } from './coverage.mjs';

// I cinque tipi condividono lo stato della pagina: cambiare tipo o ricevere
// un errore di salvataggio deve conservare i campi. Il POST è intercettato prima
// del backend, quindi questa prova non crea schede e non interroga provider.
export async function checkInstrumentCreation({ page, base, out }) {
  const endpoint = `${base}/api/cards`;
  const payloads = [];
  const rejectCreation = async route => {
    if (route.request().method() !== 'POST') return route.fallback();
    payloads.push(route.request().postDataJSON());
    await route.fulfill({ status: 400, json: { detail: 'Errore di prova: campi conservati.' } });
  };
  await page.route(endpoint, rejectCreation);
  try {
    await page.goto(`${base}/instruments/new`);
    const modes = [
      { label: 'ETF e fondi', kind: null },
      { label: 'Azioni', kind: 'stock' },
      { label: 'Obbligazioni', kind: 'bond' },
      { label: 'Certificati', kind: 'certificate' },
      { label: 'Indici', kind: 'index' }
    ];
    const main = page.locator('main');
    const selectMode = label => page.getByRole('group', { name: 'Tipo di strumento' })
      .getByRole('button', { name: label, exact: true }).click();
    const createButton = main.getByRole('region', { name: 'Nuova scheda' }).getByRole('button', { name: 'Crea scheda', exact: true });

    // Un listing già in archivio spegne il modulo e porta alla scheda esistente.
    const existingCard = (await (await page.request.get(`${base}/api/cards?instrument_type=bond`)).json()).results[0];
    if (existingCard?.isin) {
      await selectMode('Obbligazioni');
      await page.getByRole('searchbox', { name: 'ISIN da cercare' }).fill(existingCard.isin);
      await main.getByText('Già in archivio.', { exact: true }).waitFor();
      assert.equal(await createButton.isDisabled(), true);
      assert.equal(await main.getByRole('link', { name: 'Apri la scheda' }).getAttribute('href'), `/instruments/${existingCard.id}`);
      await page.getByRole('searchbox', { name: 'ISIN da cercare' }).fill('');
      await main.getByText('Già in archivio.', { exact: true }).waitFor({ state: 'detached' });
    }

    for (const mode of modes) {
      await selectMode(mode.label);
      // La categoria è una sola per la pagina: scelta nella prima vista, vale
      // anche nelle altre e arriva in ogni payload.
      if (mode === modes[0]) await main.getByLabel('Categoria predefinita').selectOption('equity');
      else assert.equal(await main.getByLabel('Categoria predefinita').inputValue(), 'equity');
      await main.getByLabel('Nome', { exact: true }).fill(`Prova ${mode.kind ?? 'fund'}`);
      // Obbligazioni e certificati prendono l'ISIN dalla ricerca; un ISIN che non è in archivio.
      if (mode.kind === 'bond' || mode.kind === 'certificate') await page.getByRole('searchbox', { name: 'ISIN da cercare' }).fill('IT00TEST0001');
      else if (mode.kind !== 'index') await main.getByLabel('ISIN', { exact: true }).fill('IT00TEST0001');
      if (mode.kind === 'stock' || mode.kind === 'index') {
        await main.getByLabel('Ticker Yahoo', { exact: true }).fill(mode.kind === 'stock' ? 'ENEL.MI' : '^GSPC');
      }
    }
    for (const mode of modes) {
      await selectMode(mode.label);
      assert.equal(await main.getByLabel('Nome', { exact: true }).inputValue(), `Prova ${mode.kind ?? 'fund'}`);
      const response = page.waitForResponse(r => r.url() === endpoint && r.request().method() === 'POST');
      await createButton.click();
      assert.equal((await response).status(), 400);
      await main.getByText('Errore di prova: campi conservati.', { exact: true }).waitFor();
      assert.equal(await main.getByLabel('Nome', { exact: true }).inputValue(), `Prova ${mode.kind ?? 'fund'}`);
      assert.equal(payloads.at(-1).name, `Prova ${mode.kind ?? 'fund'}`);
      if (mode.kind) assert.equal(payloads.at(-1).instrument_type, mode.kind);
      assert.equal(payloads.at(-1).default_category, 'equity');
    }
    assert.equal(payloads.length, modes.length);
    for (const width of widths([1440, 375, 320])) {
      await page.setViewportSize({ width, height: 1000 });
      await selectMode(modes[2].label);
      await page.screenshot({ path: join(out, `creation-bond-${width}.png`), fullPage: true });
    }
    await checkSecuritySearch({ page, base, out });
    console.log('Creazione strumenti OK: cinque moduli, stato e categoria conservati, payload dopo errore.');
  } finally {
    await page.unroute(endpoint, rejectCreation);
    await page.setViewportSize({ width: 1440, height: 1000 });
  }
}

async function checkSecuritySearch({ page, base, out }) {
  const isin = 'IT0005514473';
  const other = 'IT0005425233';
  const certificate = 'XS2725065580';
  const previewUrl = `${base}/api/cards/preview`;
  const requests = [];
  let release;
  let hold = false;
  let unavailable = false;
  const preview = async route => {
    const request = route.request().postDataJSON();
    requests.push(request);
    if (hold) await new Promise(resolve => { release = resolve; });
    const cert = request.instrument_type === 'certificate';
    await route.fulfill({ json: {
      draft: {
        primary_identifier: request.identifier, primary_identifier_type: 'isin', isin: request.identifier,
        instrument_type: request.instrument_type, name: unavailable ? null : cert ? 'Certificato di prova' : 'BTP 3,50% 15/01/2026 EUR',
        currency: unavailable ? null : 'EUR', maturity_date: unavailable ? null : '2026-01-15',
        issuer: unavailable ? null : 'Repubblica Italiana', coupon_rate: unavailable || cert ? null : 3.5,
        coupon_frequency: unavailable || cert ? null : 'semiannual', issuer_type: unavailable || cert ? null : 'government',
        status: 'active', morningstar_item_range: 0, provider_source: unavailable ? 'manual' : cert ? 'borsaitaliana' : 'mef',
        raw_sources: unavailable ? {} : cert ? { borsaitaliana: { isin: certificate } } : { mef: { url: 'https://www.dt.mef.gov.it/', as_of: '2024-01-31' } },
        missing_fields: unavailable ? ['name', 'currency'] : [], warnings: []
      }, warnings: unavailable ? ['Fonte non raggiungibile. Puoi completare i dati a mano.'] : [], link_candidates: []
    } });
  };
  await page.route(previewUrl, preview);
  const select = kind => page.getByRole('group', { name: 'Tipo di strumento' }).getByRole('button', { name: kind === 'bond' ? 'Obbligazioni' : 'Certificati', exact: true }).click();
  const found = id => page.locator('main .card', { has: page.getByRole('heading', { name: 'Trovato' }) }).getByText(id, { exact: true });
  const input = page.getByRole('searchbox', { name: 'ISIN da cercare' });
  const search = () => page.locator('main').getByRole('button', { name: 'Cerca', exact: true }).click();
  const name = page.getByLabel('Nome', { exact: true });
  const waitPreview = () => found(isin).waitFor();
  try {
    await page.goto(`${base}/instruments/new`);
    await select('bond');
    await input.fill(isin);
    await search();
    await waitPreview();
    assert.equal(await name.inputValue(), 'BTP 3,50% 15/01/2026 EUR');
    assert.equal(await page.getByLabel('Cedola annua (%)', { exact: true }).inputValue(), '3.5');
    await page.getByText(/Scaduto il/).waitFor();
    await name.fill('Il mio BTP');
    await search();
    await page.locator('main').getByRole('button', { name: 'Cerca', exact: true }).waitFor({ state: 'visible' });
    await page.waitForFunction(() => !document.querySelector('.create-search button').disabled);
    assert.equal(await name.inputValue(), 'Il mio BTP');
    for (const theme of themes(['light', 'dark'])) {
      await page.evaluate(value => { document.documentElement.dataset.theme = value; }, theme);
      for (const width of widths([1440, 375, 320])) {
        await page.setViewportSize({ width, height: 1000 });
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Overflow ricerca ${width}`);
        await page.screenshot({ path: join(out, `creation-search-${theme}-${width}.png`), fullPage: true });
      }
    }
    await input.fill(other);
    assert.equal(await name.inputValue(), '');
    assert.equal(await page.getByLabel('Cedola annua (%)', { exact: true }).inputValue(), '');

    // Una risposta partita per A non deve riempire B, neppure tornando su A.
    hold = true;
    await input.fill(isin);
    await search();
    await page.waitForFunction(() => document.body.textContent.includes('Cerco l’anagrafica'));
    while (!release) await new Promise(resolve => setTimeout(resolve, 20));
    await input.fill(other);
    const received = page.waitForResponse(previewUrl);
    release(); release = null;
    await received;
    await page.waitForTimeout(100);
    assert.equal(await name.inputValue(), '');
    assert.equal(await page.getByRole('heading', { name: 'Trovato' }).count(), 0);

    await input.fill(isin);
    await search();
    while (!release) await new Promise(resolve => setTimeout(resolve, 20));
    await select('certificate');
    const switched = page.waitForResponse(previewUrl);
    release(); release = null;
    await switched;
    hold = false;
    await input.fill(certificate);
    await search();
    await found(certificate).waitFor();
    assert.equal(requests.at(-1).instrument_type, 'certificate');
    assert.equal(await name.inputValue(), 'Certificato di prova');
    await select('bond');
    assert.equal(await name.inputValue(), '');

    unavailable = true;
    await search();
    await page.getByText(/Fonte non raggiungibile/).waitFor();
    await name.fill('Titolo manuale');
    assert.equal(await page.getByRole('button', { name: 'Crea scheda' }).isEnabled(), true);

    // Il salvataggio riesce ma il refresh fallisce: l'avviso deve sopravvivere alla navigazione.
    unavailable = false;
    await search();
    await page.waitForFunction(() => !document.querySelector('.create-search button').disabled);
    const existing = (await (await page.request.get(`${base}/api/cards`)).json()).results[0];
    const save = async route => {
      if (route.request().method() !== 'POST') return route.fallback();
      assert.equal(route.request().postDataJSON().raw_sources.mef.as_of, '2024-01-31');
      await route.fulfill({ json: { id: existing.id } });
    };
    const failPrices = route => route.fulfill({ status: 400, json: { detail: 'Storico di prova non disponibile' } });
    await page.route(`${base}/api/cards`, save);
    await page.route(`${base}/api/cards/${existing.id}/prices/refresh`, failPrices);
    try {
      await page.getByRole('button', { name: 'Crea scheda' }).click();
      await page.waitForURL(`${base}/instruments/${existing.id}`);
      await page.getByText(/Scheda obbligazione creata. Prezzi non scaricati: Storico di prova/).waitFor();
      // Creata da Strumenti, la scheda offre di crearne subito un'altra.
      assert.equal(await page.getByRole('link', { name: 'Crea un altro strumento' }).getAttribute('href'), '/instruments/new');
    } finally {
      await page.unroute(`${base}/api/cards`, save);
      await page.unroute(`${base}/api/cards/${existing.id}/prices/refresh`, failPrices);
    }
    console.log('Ricerca ISIN OK: anteprima, scadenza, correzioni, cambio titolo/tipo, risposta tardiva e avviso prezzi.');
  } finally {
    release?.();
    await page.unroute(previewUrl, preview);
    await page.evaluate(() => { document.documentElement.dataset.theme = 'light'; });
    await page.setViewportSize({ width: 1440, height: 1000 });
  }
}
