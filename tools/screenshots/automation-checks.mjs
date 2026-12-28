import assert from 'node:assert/strict';
import { join } from 'node:path';
import { themes, widths } from './coverage.mjs';

export async function checkAutomation({ page, context, api, base, out }) {
  const original = (await api('GET', '/admin/automation')).policy;
  assert.equal(original.enabled, false, 'La policy deve partire disattivata');
  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto(`${base}/automation`);
    await page.getByRole('heading', { name: 'Automazioni', level: 1 }).waitFor();
    await page.getByRole('heading', { name: 'Da guardare' }).waitFor();
    await page.getByRole('group', { name: /^La giornata delle automazioni/ }).waitFor();
    // Il mercato scelto nella riga degli strumenti va nella barra delle modifiche.
    await page.getByRole('button', { name: /^Strumenti/ }).click();
    const calendar = page.getByRole('combobox', { name: /^Calendario · / }).first();
    await calendar.selectOption('XETR');
    const draftBar = page.getByRole('region', { name: 'Modifiche non salvate' });
    await draftBar.waitFor();
    await draftBar.getByRole('button', { name: 'Scarta' }).click();
    await draftBar.waitFor({ state: 'detached' });
    await page.getByRole('button', { name: 'Impostazioni', exact: true }).click();
    await page.getByLabel('Prezzi correnti ogni').fill('45');
    await page.getByLabel('Orario dello storico e dei cambi').fill('10:15');
    await page.getByRole('button', { name: 'Restringi · XMIL' }).click();
    await page.getByLabel('Inizio · XMIL').fill('10:30');
    await draftBar.getByRole('button', { name: 'Salva impostazioni' }).click();
    await page.getByRole('status').filter({ hasText: 'Impostazioni salvate' }).waitFor();
    await page.reload();
    await page.getByLabel('Prezzi correnti ogni').waitFor();
    assert.equal(await page.getByLabel('Prezzi correnti ogni').inputValue(), '45');
    assert.equal(await page.getByLabel('Inizio · XMIL').inputValue(), '10:30');

    // Il launcher di fixture simula una vera acquisizione lenta nel thread di
    // background. UI, autenticazione e SQLite sono quelli dell'app pubblicata.
    await api('PUT', '/admin/automation', { ...original, enabled: true, quotes_enabled: false, holdings_enabled: false, fx_enabled: false });
    const deadline = Date.now() + 10000;
    let running = false;
    while (Date.now() < deadline) {
      if ((await api('GET', '/admin/automation')).running_count > 0) { running = true; break; }
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    assert(running, 'Nessuna acquisizione in background avviata');
    await page.goto(`${base}/wealth`);
    await page.locator('main').waitFor();
    assert.equal((await api('GET', '/health')).status, 'ok');
    await page.goto(`${base}/automation`);
    const master = page.getByRole('switch', { name: 'Aggiornamenti automatici' });
    assert.equal(await master.getAttribute('aria-checked'), 'true');
    await master.click();
    await page.getByRole('status').filter({ hasText: 'spenti' }).waitFor();
    assert.equal((await api('GET', '/admin/automation')).policy.enabled, false);
    const finishedDeadline = Date.now() + 10000;
    while ((await api('GET', '/admin/automation')).running_count && Date.now() < finishedDeadline) {
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    const runs = (await api('GET', '/admin/automation/runs')).results;
    assert(runs.some(run => run.status === 'error'), 'Esito del provider guasto mancante');
    const errors = (await api('GET', '/admin/automation/runs?outcome=error')).results;
    assert(errors.length && errors.every(run => ['error', 'interrupted'].includes(run.status)), 'Filtro degli errori');
    await page.goto(`${base}/automation?tab=registro`);
    await page.getByLabel('Esito').selectOption('error');
    await page.getByRole('button', { name: /^Dettagli · / }).first().click();
    await page.locator('.automation-detail').waitFor();
    await page.locator('.automation-detail').getByRole('link', { name: 'Apri in Diagnostica' }).waitFor();
    await page.goto(`${base}/automation`);
    await page.locator('.kind-card').first().waitFor();
    for (const theme of themes(['light', 'dark'])) {
      await page.evaluate(value => { localStorage.setItem('analisi-tema', value); document.documentElement.dataset.theme = value; }, theme);
      for (const width of widths([1440, 375, 320])) {
        await page.setViewportSize({ width, height: 950 });
        await page.evaluate(() => document.fonts.ready);
        const sizes = await page.evaluate(() => ({ viewport: innerWidth, content: document.documentElement.scrollWidth }));
        assert(sizes.content <= sizes.viewport, `Overflow automazioni ${theme}/${width}: ${JSON.stringify(sizes)}`);
        await page.screenshot({ path: join(out, `automation-${theme}-${width}.png`), fullPage: true });
      }
    }
    // Il backup automatico: spento di default, si accende dalla scheda Backup.
    assert.equal((await api('GET', '/admin/backups')).automatic.enabled, false);
    await page.goto(`${base}/users?tab=backup`);
    const backupSwitch = page.getByRole('switch', { name: 'Backup automatico' });
    await backupSwitch.click();
    await page.getByRole('status').filter({ hasText: 'Backup automatico acceso' }).waitFor();
    const automatic = (await api('GET', '/admin/automation')).backup;
    assert.equal(automatic.enabled, true);
    assert(automatic.next_at, 'Prossimo backup automatico mancante');
    await page.screenshot({ path: join(out, 'automation-backup-light-1440.png'), fullPage: true });
    await backupSwitch.click();
    await page.getByRole('status').filter({ hasText: 'Backup automatico spento' }).waitFor();
    assert.equal((await api('GET', '/admin/backups')).automatic.enabled, false);

    const username = `automation-viewer-${Date.now()}`;
    await api('POST', '/users', { username, password: 'password-automation-test' });
    const viewer = await context.browser().newContext();
    try {
      const login = await viewer.request.post(`${base}/api/auth/login`, { data: { username, password: 'password-automation-test' } });
      assert(login.ok());
      assert.equal((await viewer.request.get(`${base}/api/admin/automation`)).status(), 403);
      assert.equal((await viewer.request.put(`${base}/api/admin/automation`, { data: original })).status(), 403);
      const viewerPage = await viewer.newPage();
      await viewerPage.goto(`${base}/automation`);
      // La pagina non esiste per chi non amministra: si finisce sulla Panoramica.
      // Si clicca solo a reindirizzamento concluso e pagina caricata: un clic
      // mentre la Panoramica sostituisce il segnaposto di caricamento può andare
      // perso, e il menu non si apre.
      await viewerPage.waitForURL(/\/wealth$/);
      await viewerPage.getByRole('heading', { name: 'Panoramica', level: 1 }).waitFor();
      await viewerPage.getByRole('button', { name: /^Menu del profilo/ }).click();
      const menu = viewerPage.getByRole('menu', { name: 'Menu del profilo' });
      await menu.waitFor();
      assert(await menu.getByRole('menuitem', { name: 'Cronologia' }).count(), 'Menu del profilo vuoto');
      assert.equal(await menu.getByRole('menuitem', { name: 'Automazioni', exact: true }).count(), 0);
    } finally { await viewer.close(); }
  } finally {
    await api('PUT', '/admin/automation', { ...original, enabled: false });
    await api('PUT', '/admin/backups/automatic', { enabled: false, time: '03:00' });
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.evaluate(() => { localStorage.setItem('analisi-tema', 'light'); document.documentElement.dataset.theme = 'light'; });
  }
}
