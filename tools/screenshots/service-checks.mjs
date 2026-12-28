// Pagine di servizio. Accesso: l'errore dice il limite vero dei tentativi.
// Il tuo profilo: browser e sistema delle sessioni, chiusura di una sola
// sessione, nome visualizzato e password nel pannello laterale. Alla fine il
// nome torna com'era e la password non cambia, così i controlli successivi
// trovano l'app com'era.
import assert from 'node:assert/strict';
import { join } from 'node:path';

const FIREFOX = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) Gecko/20100101 Firefox/132.0';

export async function checkProfile({ page, api, base, out, browser, username, password }) {
  // Accesso con la password sbagliata, in un browser a parte: la card dice
  // quanti tentativi restano prima del blocco e colora i campi.
  const stranger = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const other = await browser.newContext({ viewport: { width: 1440, height: 900 }, userAgent: FIREFOX });
  try {
    const login = await stranger.newPage();
    await login.goto(base);
    await login.locator('input[autocomplete="username"]').fill(username);
    await login.locator('input[autocomplete="current-password"]').fill('password-sbagliata');
    const refused = login.waitForResponse(r => r.url().endsWith('/api/auth/login'));
    await login.getByRole('button', { name: 'Accedi', exact: true }).click();
    assert.equal((await refused).status(), 401);
    await login.getByRole('alert').getByText('Dopo 5 tentativi falliti in 15 minuti').waitFor();
    assert.equal(await login.locator('input[aria-invalid="true"]').count(), 2, 'Campi sbagliati non evidenziati');
    await login.getByText(/^Versione \d+\.\d+\.\d+/).waitFor();
    await login.screenshot({ path: join(out, 'service-login-error.png') });

    // Una seconda sessione "da Firefox su Windows", da chiudere dal profilo.
    const elsewhere = await other.newPage();
    const opened = await elsewhere.request.post(`${base}/api/auth/login`, { data: { username, password } });
    assert(opened.ok(), `Login della seconda sessione: ${opened.status()}`);

    const me = await api('GET', '/auth/me');
    await page.goto(`${base}/account`);
    await page.getByRole('heading', { level: 1 }).waitFor();
    const sessions = page.locator('.sessions-table tbody tr');
    const firefox = sessions.filter({ hasText: 'Firefox su Windows' });
    await firefox.waitFor();
    await sessions.filter({ hasText: 'questa sessione' }).waitFor();
    await page.screenshot({ path: join(out, 'service-profile.png'), fullPage: true });

    const closed = page.waitForResponse(r => /\/api\/auth\/sessions\/[^/]+$/.test(r.url()) && r.request().method() === 'DELETE');
    await firefox.getByRole('button', { name: /^Chiudi la sessione/ }).click();
    assert.equal((await closed).status(), 204);
    await firefox.waitFor({ state: 'detached' });
    assert.equal((await elsewhere.request.get(`${base}/api/auth/me`)).status(), 401, 'La sessione chiusa funziona ancora');

    // Nome visualizzato nel pannello laterale: cambia anche nella testata.
    await page.getByRole('button', { name: 'Nome visualizzato', exact: true }).click();
    const namePanel = page.getByRole('dialog', { name: 'Nome visualizzato' });
    await namePanel.getByLabel('Nome', { exact: true }).fill('Collaudo profilo');
    await namePanel.getByRole('button', { name: 'Salva', exact: true }).click();
    await namePanel.waitFor({ state: 'detached' });
    await page.getByRole('heading', { level: 1, name: /Collaudo profilo/ }).waitFor();
    await api('PATCH', '/auth/me', { display_name: me.display_name });

    // Cambia password: il modulo c'è, ma la prova si ferma all'errore della
    // password attuale, per non cambiare le credenziali degli altri collaudi.
    await page.getByRole('button', { name: 'Cambia password', exact: true }).click();
    const passwordPanel = page.getByRole('dialog', { name: 'Cambia password' });
    await passwordPanel.getByLabel('Password attuale').fill('non-e-questa');
    await passwordPanel.getByLabel('Nuova password', { exact: true }).fill('Nuova-password-2026');
    await passwordPanel.getByText('Password robusta').waitFor();
    await passwordPanel.getByLabel('Conferma nuova password').fill('Nuova-password-2026');
    await page.screenshot({ path: join(out, 'service-profile-password.png'), animations: 'disabled' });
    await passwordPanel.getByRole('button', { name: 'Aggiorna password', exact: true }).click();
    await passwordPanel.locator('.error-banner').getByText('La password attuale non è corretta.').waitFor();
    await passwordPanel.getByRole('button', { name: 'Annulla', exact: true }).click();
    await passwordPanel.waitFor({ state: 'detached' });
  } finally {
    await stranger.close();
    await other.close();
  }
}

// Accesso per l'assistente: token creato dal pannello con le aree, nato in
// pausa e rifiutato, aperto a tempo dalla sua riga con l'etichetta in testata, il
// registro con i rifiuti, tutto in pausa e revoca.
export async function checkAssistantAccess({ page, base, out, browser }) {
  const bot = await browser.newContext();
  try {
    await page.goto(`${base}/account#assistente`);
    const card = page.locator('#assistente');
    await card.getByText('Tutti i token in pausa', { exact: true }).waitFor();
    assert.equal(await page.locator('.assistant-chip').count(), 0, 'Etichetta in testata con i token in pausa');

    await page.getByRole('button', { name: 'Nuovo token', exact: true }).click();
    const panel = page.getByRole('dialog', { name: 'Nuovo token' });
    await panel.getByLabel(/^Nome/).fill('Collaudo E2E');
    await panel.getByRole('button', { name: 'tutto in lettura', exact: true }).click();
    await panel.getByRole('group', { name: 'Patrimonio', exact: true }).getByRole('button', { name: 'scrittura' }).click();
    await page.screenshot({ path: join(out, 'service-assistant-new-token.png'), animations: 'disabled' });
    const created = page.waitForResponse(r => r.url().endsWith('/api/auth/tokens') && r.request().method() === 'POST');
    await panel.getByRole('button', { name: 'Crea token', exact: true }).click();
    const { token, item } = await (await created).json();
    assert.equal(item.areas.patrimonio, 'write');
    assert.equal(item.areas.fisco, 'read');
    await page.locator('.token-reveal code').getByText(token).waitFor();

    const call = (method, path, data) => bot.request.fetch(`${base}/api${path}`, {
      method, data, headers: { Authorization: `Bearer ${token}` },
    });
    const paused = await call('GET', '/accounts');
    assert.equal(paused.status(), 403);
    assert.equal((await paused.json()).error_code, 'api_access_paused');

    const row = page.locator('.token-table tbody tr', { hasText: 'Collaudo E2E' });
    await row.getByText('In pausa', { exact: true }).waitFor();
    const opened = page.waitForResponse(r => r.url().endsWith(`/api/auth/tokens/${item.id}/access`));
    await row.getByRole('group', { name: 'Apri il token Collaudo E2E per' }).getByRole('button', { name: '2 ore', exact: true }).click();
    assert.equal((await (await opened).json()).state, 'timed');
    await page.locator('.assistant-chip.timed').getByText(/^Assistente · fino (alle|al \d\d\/\d\d alle) \d\d:\d\d$/).waitFor();
    await row.getByText(/^Aperto fino (alle|al \d\d\/\d\d alle) \d\d:\d\d$/).waitFor();
    await card.getByText('1 token aperto', { exact: true }).waitFor();
    assert.equal((await call('GET', '/accounts')).status(), 200);
    assert.equal((await call('POST', '/tax-wallets', {})).status(), 403);

    await page.reload();
    // Il registro e' chiuso di default: si apre dal titolo, che dice quante voci ha.
    const logCard = page.locator('details.token-log-card');
    assert.equal(await logCard.evaluate((node) => node.open), false, 'Registro del profilo aperto di default');
    await logCard.locator('summary').getByText(/^\d+ voc[ei] · /).waitFor();
    await logCard.locator('summary').click();
    const log = page.locator('.token-log tbody');
    await log.getByText('Fisco in sola lettura', { exact: true }).waitFor();
    await log.getByText('token in pausa', { exact: true }).waitFor();
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await page.screenshot({ path: join(out, 'service-assistant-open.png'), fullPage: true, animations: 'disabled' });

    await card.getByRole('button', { name: 'Metti tutto in pausa', exact: true }).click();
    await card.getByText('Tutti i token in pausa', { exact: true }).waitFor();
    await page.locator('.assistant-chip').waitFor({ state: 'detached' });
    assert.equal((await call('GET', '/accounts')).status(), 403);
    await row.getByText('In pausa', { exact: true }).waitFor();
    const revoked = page.waitForResponse(r => r.url().includes('/api/auth/tokens/') && r.request().method() === 'DELETE');
    await row.getByRole('button', { name: 'Revoca il token Collaudo E2E' }).click();
    assert.equal((await revoked).status(), 204);
    await row.getByText('revocato', { exact: true }).waitFor();
  } finally {
    await bot.close();
  }
}

// Accesso per l'assistente degli altri utenti (giro A2): l'amministratore accende
// l'interruttore, l'utente crea il suo token senza permessi da amministratore e
// lo apre; l'amministratore vede stato e registro senza percorsi, mette in pausa
// e spegne, con la revoca dei token. L'utente creato si elimina alla fine.
export async function checkAssistantForUsers({ page, api, base, out, browser }) {
  const username = `assistente-${Date.now()}`;
  const password = 'Assistente-2026!';
  const user = await api('POST', '/users', { username, password, display_name: 'Laura Collaudo' });
  const member = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const bot = await browser.newContext();
  try {
    await page.goto(`${base}/users`);
    const row = page.locator(`tr[data-username="${username}"]`);
    const enabled = page.waitForResponse(r => r.url().endsWith(`/api/users/${user.id}`) && r.request().method() === 'PATCH');
    await row.getByRole('switch', { name: /Accesso per l'assistente di/ }).click();
    assert((await enabled).ok());
    const block = page.locator(`.assistant-user[data-username="${username}"]`);
    const blockState = block.locator('.assistant-user-top .assistant-mini');
    await blockState.getByText('In pausa').waitFor();

    const laura = await member.newPage();
    const login = await laura.request.post(`${base}/api/auth/login`, { data: { username, password } });
    assert(login.ok(), `Login di ${username}: ${login.status()}`);
    await laura.goto(`${base}/account#assistente`);
    const card = laura.locator('#assistente');
    await card.getByText('Tutti i token in pausa', { exact: true }).waitFor();
    await laura.getByRole('button', { name: 'Nuovo token', exact: true }).click();
    const panel = laura.getByRole('dialog', { name: 'Nuovo token' });
    assert.equal(await panel.getByText('Permessi da amministratore').count(), 0, 'Permessi da amministratore offerti a un utente secondario');
    assert(await panel.getByRole('switch', { name: /Può cancellare/ }).isDisabled(), 'Può cancellare senza il permesso');
    assert(!(await panel.getByRole('switch', { name: /Identificativi in chiaro/ }).isChecked()), 'Mascheratura spenta per default');
    await panel.getByLabel(/^Nome/).fill('Claude di Laura');
    await laura.screenshot({ path: join(out, 'service-assistant-member-token.png'), animations: 'disabled' });
    const created = laura.waitForResponse(r => r.url().endsWith('/api/auth/tokens') && r.request().method() === 'POST');
    await panel.getByRole('button', { name: 'Crea token', exact: true }).click();
    const { token, item } = await (await created).json();
    assert.equal(item.admin_rights, false);
    assert.equal(item.mask_identifiers, true);
    await laura.getByRole('group', { name: 'Apri il token Claude di Laura per' }).getByRole('button', { name: '1 ora', exact: true }).click();
    await laura.locator('.assistant-chip.timed').waitFor();

    const call = (method, path, data) => bot.request.fetch(`${base}/api${path}`, {
      method, data, headers: { Authorization: `Bearer ${token}` },
    });
    const account = await call('POST', '/accounts', { name: 'Conto di Laura' });
    assert(account.ok(), `Scrittura col token di Laura: ${account.status()}`);
    assert.equal(account.headers()['x-authenticated-user'], user.id);

    await page.reload();
    await blockState.getByText(/^Aperto fino (alle|al \d\d\/\d\d alle) \d\d:\d\d$/).waitFor();
    await block.locator('.token-table').getByText(/^Aperto fino /).waitFor();
    await block.locator('.token-table').getByText('Claude di Laura').waitFor();
    // Il registro e' chiuso di default: si apre dal riassunto con il numero di voci.
    const fold = block.locator('details.assistant-log');
    assert.equal(await fold.evaluate((node) => node.open), false, 'Registro dell\'utente aperto di default');
    await fold.locator('summary').getByText(/^\d+ voc[ei]$/).waitFor();
    await fold.locator('summary').click();
    const log = block.locator('.token-log');
    await log.getByText('POST', { exact: true }).first().waitFor();
    assert.equal(await log.getByText('/api/accounts').count(), 0, 'Percorso mostrato all\'amministratore');
    await page.screenshot({ path: join(out, 'service-assistant-users.png'), fullPage: true, animations: 'disabled' });

    await block.getByRole('button', { name: 'Metti tutto in pausa', exact: true }).click();
    await blockState.getByText('In pausa').waitFor();
    assert.equal((await call('GET', '/accounts')).status(), 403);

    await row.getByRole('switch', { name: /Accesso per l'assistente di/ }).click();
    await page.getByRole('alertdialog').getByRole('button', { name: 'Spegni e revoca i token', exact: true }).click();
    await block.getByText('interruttore spento').waitFor();
    assert.equal((await call('GET', '/accounts')).status(), 401);
  } finally {
    await bot.close();
    await member.close();
    await api('DELETE', `/users/${user.id}`);
  }
}

// Utenti e profili a tre linguette. Utenti: nuovo utente nel pannello laterale,
// "Può cancellare" come interruttore che salva subito, disabilita ed elimina dal
// menu ⋯. Persone gestite in card, con rinomina ed eliminazione. Backup: crea
// adesso, versione nella tabella, cartella verificata nel pannello laterale.
// Tutto ciò che crea lo elimina, così i controlli successivi trovano l'app com'era.
export async function checkUsersAndProfiles({ page, api, base, out }) {
  const username = `servizio-${Date.now()}`;
  await page.goto(`${base}/users`);
  const tabs = page.getByRole('navigation', { name: 'Schede di Utenti e profili' });
  await tabs.getByRole('button', { name: /^Utenti/ }).waitFor();

  await page.getByRole('button', { name: 'Nuovo utente', exact: true }).click();
  const newUser = page.getByRole('dialog', { name: 'Nuovo utente' });
  await newUser.getByLabel('Username').fill(username);
  await newUser.getByLabel('Nome visualizzato').fill('Collaudo Servizio');
  await newUser.getByLabel('Password iniziale').fill('Servizio-2026!');
  await newUser.getByRole('button', { name: 'Crea utente', exact: true }).click();
  await newUser.waitFor({ state: 'detached' });
  const row = page.locator(`tr[data-username="${username}"]`);
  await row.waitFor();
  const created = (await api('GET', '/users')).results.find(u => u.username === username);
  assert(created && !created.can_delete, 'Utente creato con il permesso di cancellare');

  const saved = page.waitForResponse(r => r.url().endsWith(`/api/users/${created.id}`) && r.request().method() === 'PATCH');
  await row.getByRole('switch', { name: /può cancellare/ }).click();
  assert((await saved).ok());
  await row.getByRole('switch', { checked: true }).waitFor();
  assert((await api('GET', '/users')).results.find(u => u.id === created.id).can_delete, 'Interruttore non salvato');

  await row.getByRole('button', { name: `Azioni su ${username}` }).click();
  await page.getByRole('menuitem', { name: /^Disabilita/ }).click();
  await row.getByText('Disabilitato', { exact: true }).waitFor();
  await page.screenshot({ path: join(out, 'service-users.png'), fullPage: true });
  await row.getByRole('button', { name: `Azioni su ${username}` }).click();
  await page.getByRole('menuitem', { name: /^Elimina utente/ }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Elimina', exact: true }).click();
  await row.waitFor({ state: 'detached' });

  // Persone gestite in card.
  await tabs.getByRole('button', { name: /^Persone gestite/ }).click();
  await page.getByRole('button', { name: 'Nuova persona', exact: true }).first().click();
  const newPerson = page.getByRole('dialog', { name: 'Nuova persona' });
  await newPerson.getByLabel('Nome').fill('Persona Collaudo');
  await newPerson.getByRole('button', { name: 'Crea la persona', exact: true }).click();
  const card = page.getByRole('article', { name: 'Persona Collaudo' });
  await card.getByText('Patrimonio').waitFor();
  await card.getByRole('button', { name: 'Lavora per Persona', exact: true }).waitFor();
  await page.screenshot({ path: join(out, 'service-people.png'), fullPage: true });
  await card.getByRole('button', { name: 'Azioni su Persona Collaudo' }).click();
  await page.getByRole('menuitem', { name: 'Rinomina', exact: true }).click();
  const rename = page.getByRole('dialog', { name: /^Rinomina/ });
  await rename.getByLabel('Nome').fill('Persona Rinominata');
  await rename.getByRole('button', { name: 'Salva', exact: true }).click();
  const renamed = page.getByRole('article', { name: 'Persona Rinominata' });
  await renamed.waitFor();
  await renamed.getByRole('button', { name: 'Azioni su Persona Rinominata' }).click();
  await page.getByRole('menuitem', { name: /^Elimina la persona/ }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Elimina', exact: true }).click();
  await renamed.waitFor({ state: 'detached' });

  // Backup: crea adesso, la versione nella tabella, la cartella verificata.
  await tabs.getByRole('button', { name: /^Backup/ }).click();
  const backup = page.waitForResponse(r => r.url().endsWith('/api/admin/backups') && r.request().method() === 'POST');
  await page.getByRole('button', { name: 'Crea backup adesso', exact: true }).click();
  const made = await (await backup).json();
  await page.getByRole('status').getByText(`Backup creato: ${made.filename}.`).waitFor();
  assert(made.app_version, 'Backup senza versione');
  await page.locator('.backup-list tbody tr').filter({ hasText: made.filename }).getByText(made.app_version).waitFor();
  await page.getByRole('button', { name: 'Cambia', exact: true }).click();
  const folder = page.getByRole('dialog', { name: 'Cartella dei backup' });
  await folder.getByRole('button', { name: 'Verifica la scrittura', exact: true }).click();
  await folder.getByText('Si può scrivere in').waitFor();
  await page.screenshot({ path: join(out, 'service-backup-folder.png'), animations: 'disabled' });
  await folder.getByRole('button', { name: 'Annulla', exact: true }).click();
  await folder.waitFor({ state: 'detached' });
  await page.screenshot({ path: join(out, 'service-backup.png'), fullPage: true });
}
