import assert from 'node:assert/strict';
import { join } from 'node:path';
import { themes, widths } from './coverage.mjs';

export async function checkUiBasics({ page, context, base, out }) {
  for (const [family, file, weight] of [
    ['IBM Plex Sans', 'ibm-plex-sans-400', 400],
    ['IBM Plex Sans', 'ibm-plex-sans-500', 500],
    ['IBM Plex Sans', 'ibm-plex-sans-600', 600],
    ['IBM Plex Mono', 'ibm-plex-mono-400', 400],
    ['IBM Plex Mono', 'ibm-plex-mono-500', 500]
  ]) {
    const response = await context.request.get(`${base}/fonts/${file}.woff2`);
    assert.equal(response.status(), 200);
    assert.match(response.headers()['content-type'], /font\/woff2/);
    assert.equal((await response.body()).subarray(0, 4).toString(), 'wOF2');
    assert(await page.evaluate(async ({ family, weight }) => {
      const faces = await document.fonts.load(`${weight} 16px "${family}"`);
      return faces.length > 0 && faces.every(face => face.status === 'loaded');
    }, { family, weight }), `Font non caricato: ${family} ${weight}`);
  }
  for (const path of ['/fonts/missing.woff2', '/assets/missing.js', '/missing.css']) {
    const response = await context.request.get(base + path);
    assert.equal(response.status(), 404);
    assert(!response.headers()['content-type'].includes('text/html'));
  }

  for (const path of ['/wealth', '/portfolios', '/groups', '/accounts', '/brokers', '/models', '/account']) {
    await page.goto(base + path);
    // La vecchia vista "Liquidità + investimenti" è ora la pagina unica dei conti.
    if (path === '/brokers') await page.waitForURL(/\/accounts$/);
    const link = page.getByRole('navigation', { name: 'Navigazione principale' }).getByRole('link', { name: 'Patrimonio', exact: true });
    await link.waitFor();
    const active = ['/wealth', '/portfolios', '/groups', '/accounts', '/brokers'].includes(path);
    assert.equal(await link.evaluate(el => el.classList.contains('active')), active, path);
    assert.equal(await link.getAttribute('aria-current'), active ? 'page' : null, path);
    if (path === '/brokers') {
      assert.equal(await page.getByRole('navigation', { name: 'Sezioni del patrimonio' }).getByRole('link', { name: 'Conti e intermediari' }).getAttribute('aria-current'), 'page');
      await page.locator('main table tbody tr').first().waitFor();
      assert.equal(await page.locator('.error-banner').count(), 0);
      await page.screenshot({ path: join(out, 'phase3-brokers-after.png'), fullPage: true });
    }
  }

  // Le linguette dei Modelli: "Modelli" resta accesa anche nei dettagli.
  for (const [path, tab] of [['/models', 'Modelli'], ['/models/targets/new', 'Modelli'], ['/models/equivalents', 'Strumenti equivalenti'], ['/models/construction', 'Laboratorio CMA']]) {
    await page.goto(base + path);
    const nav = page.getByRole('navigation', { name: 'Sezioni dei modelli' });
    await nav.waitFor();
    assert.equal(await nav.locator('[aria-current="page"]').innerText(), tab, path);
  }

  await page.goto(`${base}/instruments`);
  // Elimina sta nel menu ⋯ della riga: il focus torna al pulsante del menu.
  const opener = page.getByRole('button', { name: /^Azioni · / }).first();
  const dialog = page.getByRole('alertdialog');
  for (const width of widths([1440, 375, 320])) {
    await page.setViewportSize({ width, height: 900 });
    for (const dark of themes([false, true])) {
      await page.emulateMedia({ colorScheme: dark ? 'dark' : 'light' });
      await opener.click();
      await page.getByRole('menuitem', { name: 'Elimina scheda' }).click();
      await dialog.waitFor();
      assert(await dialog.evaluate(el => el.matches(':modal')), 'Dialogo non modale');
      assert(await dialog.getByRole('button', { name: 'Annulla' }).evaluate(el => el === document.activeElement), 'Focus iniziale non prudente');
      for (const key of ['Shift+Tab', 'Tab', 'Tab', 'Tab', 'Shift+Tab']) {
        await page.keyboard.press(key);
        assert(await dialog.evaluate(el => el.contains(document.activeElement)), `Focus uscito: ${key}`);
      }
      // Anche focus() programmato sullo sfondo deve essere inefficace.
      await page.getByRole('navigation', { name: 'Navigazione principale' }).getByRole('link', { name: 'Analisi', exact: true }).evaluate(el => el.focus());
      assert(await dialog.evaluate(el => el.contains(document.activeElement)), 'Sfondo interagibile');
      const box = await dialog.boundingBox();
      assert(box.x >= 0 && box.x + box.width <= width, 'Dialogo fuori dal viewport');
      await page.screenshot({ path: join(out, `phase3-dialog-${width}-${dark ? 'dark' : 'light'}.png`) });
      await page.keyboard.press('Escape');
      await dialog.waitFor({ state: 'detached' });
      assert(await opener.evaluate(el => el === document.activeElement), 'Focus non ripristinato');
    }
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.emulateMedia({ colorScheme: 'light' });
  const openDelete = async () => {
    await opener.click();
    await page.getByRole('menuitem', { name: 'Elimina scheda' }).click();
  };
  await openDelete();
  await dialog.getByRole('button', { name: 'Annulla' }).click();
  await dialog.waitFor({ state: 'detached' });
  assert(await opener.evaluate(el => el === document.activeElement));
  await openDelete();
  await page.mouse.click(1, 1);
  await dialog.waitFor({ state: 'detached' });
  assert(await opener.evaluate(el => el === document.activeElement));
  // Conferma positiva su un'azione reversibile della sola fixture: archiviata,
  // la scheda esce dall'elenco delle attive e si ritrova fra le archiviate.
  const name = (await opener.getAttribute('aria-label')).replace(/^Azioni · /, '');
  await opener.click();
  await page.getByRole('menuitem', { name: 'Archivia scheda' }).click();
  await dialog.getByRole('button', { name: 'Archivia', exact: true }).click();
  await page.getByText(`"${name}" archiviata.`).waitFor();
  await page.getByLabel('Stato').selectOption('archived');
  const archived = page.getByRole('button', { name: `Azioni · ${name}`, exact: true });
  await archived.click();
  await page.getByRole('menuitem', { name: 'Ripristina scheda' }).click();
  await dialog.getByRole('button', { name: 'Ripristina', exact: true }).click();
  await page.getByText(`"${name}" ripristinata.`).waitFor();
  await page.getByLabel('Stato').selectOption('active');
  await page.getByRole('button', { name: `Azioni · ${name}`, exact: true }).waitFor();
  console.log('UI OK: 5 font, statici 404, navigazione, dialogo/focus/sfondo a 1440/375/320 px in chiaro e scuro.');
}
