import assert from 'node:assert/strict';
import { join } from 'node:path';
import { themes, widths } from './coverage.mjs';

export async function checkHoldingsPolicy({ page, context, api, base, out, card }) {
  const original = await api('GET', `/cards/${card.id}`);
  const path = `/cards/${card.id}`;
  const update = value => page.waitForResponse(r => r.url().endsWith(path) && r.request().method() === 'PATCH')
    .then(async response => { assert(response.ok()); assert.equal((await response.json()).holdings_download_policy, value); });
  try {
    await page.goto(`${base}/instruments/${card.id}?view=composition`);
    // Il download è un controllo segmentato nella card degli aggiornamenti.
    const policy = page.getByRole('group', { name: 'Download della composizione', exact: true });
    const option = { enabled: 'Attivo', paused: 'In pausa', not_applicable: 'Non previsto' };
    await policy.waitFor().catch(async error => {
      await page.screenshot({ path: join(out, 'holdings-policy-failure.png'), fullPage: true });
      console.error('Holdings page:', page.url());
      throw error;
    });
    for (const value of ['paused', 'not_applicable']) {
      const saved = update(value);
      await policy.getByRole('button', { name: option[value], exact: true }).click();
      await saved;
      await page.getByText('Impostazione download della composizione salvata.', { exact: true }).waitFor();
      const blocked = await context.request.post(`${base}/api${path}/holdings/refresh`, { data: {} });
      assert.equal(blocked.status(), 409);
      assert.equal((await blocked.json()).detail.code, value === 'paused' ? 'holdings_download_paused' : 'holdings_not_applicable');
      const automation = await api('GET', '/admin/automation');
      assert.equal(automation.cards.find(c => c.card_id === card.id).holdings_download_policy, value);
      // Nel pannello Morningstar resta spento, un CSV del gestore si carica comunque.
      await page.getByRole('button', { name: 'Aggiorna composizione', exact: true }).click();
      const panel = page.locator('dialog.side-panel');
      assert(await panel.getByRole('button', { name: 'Scarica composizione', exact: true }).isDisabled());
      await panel.getByRole('group', { name: 'Fonte della composizione' }).getByRole('button', { name: 'CSV del gestore' }).click();
      assert(await panel.getByRole('button', { name: 'Carica composizione', exact: true }).isEnabled());
      await panel.getByRole('button', { name: 'Annulla', exact: true }).click();
      await panel.waitFor({ state: 'detached' });
      if (value === 'paused') {
        const resumed = update('enabled');
        await policy.getByRole('button', { name: 'Attivo', exact: true }).click();
        await resumed;
      }
    }
    await page.reload();
    await policy.waitFor();
    assert.equal(await policy.getByRole('button', { name: 'Non previsto', exact: true }).getAttribute('aria-pressed'), 'true');
    const current = await api('GET', path);
    assert.equal(current.holding_snapshots.length, original.holding_snapshots.length);
    assert.equal(current.selected_snapshot?.id, original.selected_snapshot?.id);
    for (const theme of themes(['light', 'dark'])) {
      await page.evaluate(value => { document.documentElement.dataset.theme = value; }, theme);
      for (const width of widths([1440, 375, 320])) {
        await page.setViewportSize({ width, height: 1000 });
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        await page.screenshot({ path: join(out, `holdings-policy-${width}-${theme}.png`), fullPage: true, animations: 'disabled' });
      }
    }

    // Exercise the actual creation flow without creating another card or contacting providers.
    let holdingsCalls = 0;
    const create = async route => {
      if (route.request().method() !== 'POST') return route.fallback();
      assert.equal(route.request().postDataJSON().holdings_download_policy, 'not_applicable');
      await route.fulfill({ json: { ...original, holdings_download_policy: 'not_applicable' } });
    };
    const holdings = async route => { holdingsCalls++; await route.fulfill({ status: 409, json: { detail: 'Unexpected download' } }); };
    const prices = route => route.fulfill({ json: { results: [] } });
    await page.route(`${base}/api/cards`, create);
    await page.route(`${base}/api${path}/holdings/refresh`, holdings);
    await page.route(`${base}/api${path}/prices/refresh`, prices);
    try {
      await page.goto(`${base}/instruments/new`);
      await page.getByRole('group', { name: 'Download della composizione' })
        .getByRole('button', { name: 'Non previsto', exact: true }).click();
      await page.locator('main').getByLabel('Nome', { exact: true }).fill('ETF senza holdings');
      // Un ISIN che non è in archivio: con quello della scheda il modulo si spegne ("Già in archivio").
      await page.locator('main').getByLabel('ISIN', { exact: true }).fill('IE00TEST0001');
      const created = page.waitForResponse(r => r.url() === `${base}/api/cards` && r.request().method() === 'POST');
      await page.getByRole('button', { name: 'Crea scheda', exact: true }).click();
      assert((await created).ok());
      await page.waitForURL(url => url.pathname === `/instruments/${card.id}`);
      assert.equal(holdingsCalls, 0);
    } finally {
      await page.unroute(`${base}/api/cards`, create);
      await page.unroute(`${base}/api${path}/holdings/refresh`, holdings);
      await page.unroute(`${base}/api${path}/prices/refresh`, prices);
    }
  } finally {
    await api('PATCH', path, { holdings_download_policy: original.holdings_download_policy });
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.evaluate(() => { delete document.documentElement.dataset.theme; });
  }
  console.log('Holdings OK: pausa, ripresa, esclusione, CSV disponibile, snapshot conservati e creazione senza download.');
}
