// Varianti coperte dal collaudo E2E. Tema scuro e larghezze mobili sono spenti
// per scelta: l'app oggi si usa solo da desktop in tema chiaro, e ogni variante
// in più moltiplica catture e tempi senza proteggere ciò che si usa davvero.
// I collaudi restano scritti per tutte le varianti: E2E_DARK=1 ed E2E_MOBILE=1
// le riaccendono senza toccare i singoli controlli.
export const DARK = process.env.E2E_DARK === '1';
export const MOBILE = process.env.E2E_MOBILE === '1';

/** Larghezza sotto la quale una vista è considerata mobile. */
const DESKTOP_MIN_WIDTH = 1024;

/** Le larghezze da provare fra quelle scritte nel controllo. */
export function widths(list) {
  return MOBILE ? list : list.filter(width => width >= DESKTOP_MIN_WIDTH);
}

/** I temi da provare: 'light'/'dark' oppure false/true (scuro sì o no). */
export function themes(list) {
  return DARK ? list : list.filter(theme => theme === 'light' || theme === false);
}

/** Il tema si sceglie dal menu del profilo: lo apre, preme la scelta e lo chiude. */
export async function chooseTheme(page, label) {
  await page.getByRole('button', { name: /^Menu del profilo/ }).click();
  await page.getByRole('group', { name: 'Tema' }).getByRole('button', { name: label, exact: true }).click();
  await page.keyboard.press('Escape');
}

/** Un'azione del menu "⋯" di una riga del registro operazioni (Modifica, Ripeti operazione, Elimina). */
export async function rowAction(row, name) {
  await row.getByRole('button', { name: /^Azioni · / }).click();
  // Il menu aperto è uno solo: si cerca nella pagina, perché il registro può
  // riordinarsi (una riga appena salvata sale in cima) mentre il menu è aperto.
  await row.page().getByRole('menuitem', { name, exact: true }).click();
}

/** Il modulo delle operazioni sta in un pannello laterale: lo apre se è chiuso. */
export async function openNewOperation(page) {
  if (await page.locator('dialog.side-panel form.transaction-form').count()) return;
  await page.getByRole('button', { name: 'Nuova operazione', exact: true }).click();
  await page.locator('dialog.side-panel form.transaction-form').waitFor();
}

/** Aggiunge voci al Confronto dal pannello "Aggiungi" (strumenti, modelli, portafogli) e lo chiude. */
export async function addToComparison(page, ...names) {
  await page.getByRole('region', { name: 'Selezione del confronto' }).getByRole('button', { name: 'Aggiungi', exact: true }).click();
  const list = page.getByRole('region', { name: 'Archivio, modelli e portafogli' });
  for (const name of names) {
    const button = list.getByRole('button', { name: `Aggiungi ${name}`, exact: true });
    await button.waitFor();
    await button.click();
    await button.waitFor({ state: 'detached' });
  }
  await page.locator('dialog.side-panel').getByRole('button', { name: 'Fine', exact: true }).click();
  await page.locator('dialog.side-panel').waitFor({ state: 'detached' });
}

/** Il menu ⋯ di una voce nella barra del Confronto. */
export async function comparisonItemAction(page, title, name) {
  await page.getByRole('button', { name: `Azioni su ${title}`, exact: true }).click();
  // Il nome di una voce comprende il suo suggerimento ("Duplica a leva la prima leva libera…").
  await page.getByRole('menuitem', { name: new RegExp(`^${name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}`) }).click();
}

// Analisi fattoriale.
/** Il pannello di configurazione: aperto da Modifica, con l'archivio caricato. */
export async function openFactorConfig(page) {
  await page.locator('.fa-page:not([data-loading])').waitFor();
  const panel = page.locator('dialog.side-panel');
  if (!await panel.isVisible()) await page.getByRole('button', { name: 'Modifica', exact: true }).click();
  await panel.getByLabel('Portafoglio da analizzare', { exact: true }).waitFor();
  return panel;
}

/** Sceglie un bottone di un controllo segmentato del pannello. */
export async function pick(scope, group, option) {
  await scope.getByRole('group', { name: group, exact: true }).getByRole('button', { name: option, exact: true }).click();
}

export const factorMenu = async (page, item) => {
  await page.getByRole('button', { name: "Altre azioni sull'analisi fattoriale", exact: true }).click();
  await page.getByRole('menuitem', { name: item }).click();
};
