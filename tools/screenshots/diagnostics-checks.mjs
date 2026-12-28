// Diagnostica a quattro linguette: il debug nella testata (attiva, +30
// minuti, disattiva), i problemi con la fascia e le ultime 24 ore, gli
// eventi di un problema con il filtro in pillola, il JSON nella riga, il
// report, la scheda Sistema e il collegamento dalle altre pagine.
import assert from 'node:assert/strict';
import { join } from 'node:path';
import { themes, widths } from './coverage.mjs';

export async function checkDiagnostics({ page, context, api, base, out, card }) {
  await api('POST', '/admin/diagnostics/debug', { action: 'stop' });
  await page.goto(`${base}/diagnostics`);
  await page.getByRole('heading', { name: 'Diagnostica', exact: true }).waitFor();
  const tabs = page.getByRole('navigation', { name: 'Schede della Diagnostica' });
  const current = name => tabs.locator('button[aria-current="page"]', { hasText: name }).waitFor();
  await current('Problemi');
  await page.getByText('Registrazione ordinaria', { exact: true }).waitFor();
  const activated = page.waitForResponse(r => r.url().endsWith('/diagnostics/debug'));
  await page.getByRole('button', { name: 'Debug per 30 minuti' }).click();
  assert((await (await activated).json()).debug_active);
  await page.getByText(/^Debug dettagliato fino alle \d\d:\d\d$/).waitFor();
  const initial = await api('GET', '/admin/diagnostics/status');
  const extended = page.waitForResponse(r => r.url().endsWith('/diagnostics/debug'));
  await page.getByRole('button', { name: '+30 minuti', exact: true }).click();
  const next = await (await extended).json();
  assert(new Date(next.expires_at) - new Date(initial.expires_at) >= 1799000);

  const failure = await context.request.post(`${base}/api/cards/${card.id}/prices/refresh?force=true`);
  assert.equal(failure.status(), 400);
  const reference = failure.headers()['x-request-id'];
  assert(reference);
  await page.getByLabel('Richiesta o operazione').fill(reference);
  await page.getByLabel('Gravità', { exact: true }).selectOption('ERROR');
  const row = page.locator('.diagnostics-issue').first();
  await row.waitFor();
  const issues = await api('GET', `/admin/diagnostics/issues?reference=${reference}&level=ERROR`);
  assert(issues.issues.length > 0);
  assert(issues.issues.every(issue => issue.attempt_count > 0 && issue.event_count >= issue.attempt_count));
  // Le ultime 24 ore: 24 tratti, quello dell'ora in corso acceso.
  assert.equal(issues.issues[0].hours.length, 24);
  assert(issues.issues[0].hours[23] > 0);
  assert.equal(await row.locator('.diag-hours span').count(), 24);
  assert(await row.locator('.diag-hours span').last().evaluate(el => el.classList.contains('on')));
  assert.equal(issues.summary.errors, issues.issues.filter(i => i.level === 'ERROR').length);
  await page.locator('.diag-band').getByText('Errori', { exact: true }).waitFor();
  await row.getByText('aperto', { exact: true }).waitFor();
  for (const width of widths([1440, 375, 320])) {
    await page.setViewportSize({ width, height: 1000 });
    for (const theme of themes(['light', 'dark'])) {
      await page.evaluate(value => { document.documentElement.dataset.theme = value; }, theme);
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await page.screenshot({ path: join(out, `diagnostic-issues-${width}-${theme}.png`), fullPage: true, animations: 'disabled' });
    }
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.evaluate(() => { delete document.documentElement.dataset.theme; });

  // "Eventi" di un problema: registro filtrato con il problema in una pillola.
  await row.getByRole('button', { name: /^Eventi di / }).click();
  await current('Registro eventi');
  await page.getByText(/^Eventi del problema:/).waitFor();
  await page.locator('.diagnostics-event').first().waitFor();
  const filtered = await api('GET', `/admin/diagnostics/events?reference=${reference}&level=ERROR`);
  assert(filtered.events.length > 0);
  assert(filtered.events.every(e => e.request_id === reference && e.level === 'ERROR'));
  await page.locator('.diagnostics-event tr.clickable-row').first().click();
  const json = page.locator('.diagnostics-event pre').first();
  assert(await json.isVisible());
  assert.equal(JSON.parse(await json.innerText()).request_id, reference);
  await page.screenshot({ path: join(out, 'diagnostics-events-1440-light.png'), fullPage: true, animations: 'disabled' });
  await page.getByRole('button', { name: 'Togli il filtro del problema' }).click();
  await page.getByText(/^Eventi del problema:/).waitFor({ state: 'detached' });

  const exported = await context.request.get(new URL(await page.getByRole('link', { name: 'Scarica report' }).getAttribute('href'), base).href);
  assert(exported.ok());
  const report = await exported.json();
  assert.equal(report.schema_version, 2);
  assert(report.issue_summary.issues.length > 0);
  assert(report.events.some(e => e.request_id === reference));
  assert(!JSON.stringify(report).includes('invarianti-2026'));

  // Sistema: applicazione e provider in due card, senza contattare nessuno.
  await tabs.getByRole('button', { name: 'Sistema' }).click();
  await page.getByRole('heading', { name: 'Applicazione', exact: true }).waitFor();
  await page.getByRole('heading', { name: 'Provider', exact: true }).waitFor();
  const status = await api('GET', '/admin/diagnostics/status');
  assert.equal(typeof status.providers, 'object');
  await page.locator('.diag-kv').first().getByText(status.app_version, { exact: true }).waitFor();
  for (const width of widths([1440, 375, 320])) {
    await page.setViewportSize({ width, height: 900 });
    for (const theme of themes(['light', 'dark'])) {
      await page.evaluate(value => { document.documentElement.dataset.theme = value; }, theme);
      const dimensions = await page.evaluate(() => ({ width: innerWidth, scroll: document.documentElement.scrollWidth }));
      assert(dimensions.scroll <= width, `Diagnostica overflow: ${JSON.stringify(dimensions)}`);
      await page.screenshot({ path: join(out, `diagnostics-${width}-${theme}.png`), fullPage: true, animations: "disabled" });
    }
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.evaluate(() => { delete document.documentElement.dataset.theme; });
  await page.getByRole('button', { name: 'Disattiva', exact: true }).click();
  await page.getByText('Registrazione ordinaria', { exact: true }).waitFor();

  // Replay the real, already-recorded API failure at the card endpoint:
  // card refresh may resolve a listing before the fixture's provider override.
  // This browser transport check must never start a Morningstar browser.
  const cardRefresh = `**/api/cards/${card.id}/prices/refresh`;
  await page.route(cardRefresh, route => route.fulfill({
    status: 400, contentType: 'application/json',
    headers: { 'X-Request-ID': reference }, body: JSON.stringify({ detail: 'Provider simulato non raggiungibile.' })
  }));
  await page.goto(`${base}/instruments/${card.id}`);
  const uiFailure = page.waitForResponse(r => r.url().endsWith(`/cards/${card.id}/prices/refresh`));
  await page.getByRole('button', { name: 'Aggiorna prezzi', exact: true }).first().click();
  const failedResponse = await uiFailure;
  await page.unroute(cardRefresh);
  assert.equal(failedResponse.status(), 400);
  await page.getByRole('link', { name: 'Apri la diagnostica dell’ultima operazione non riuscita' }).click();
  await page.getByRole('heading', { name: 'Diagnostica', exact: true }).waitFor();
  // Un riferimento senza scheda apre il registro eventi già filtrato.
  await current('Registro eventi');
  assert.equal(await page.getByLabel('Richiesta o operazione').inputValue(), failedResponse.headers()['x-request-id']);
  await page.goto(`${base}/diagnostics?reference=${reference}`);
  assert.equal(await page.getByLabel('Richiesta o operazione').inputValue(), reference);
  await page.getByRole('button', { name: 'Debug per 30 minuti' }).waitFor();
  console.log('Diagnostica OK: debug in testata, problemi con le 24 ore, eventi del problema, JSON nella riga, export, Sistema e layout.');
}
