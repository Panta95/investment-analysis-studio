import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { join, resolve } from 'node:path';
import { themes, widths, chooseTheme } from './coverage.mjs';

export async function checkConstruction({ page, context, api, base, out }) {
  const root = resolve(import.meta.dirname, '../..');
  const python = join(process.env.VENV_DIR || join(root, 'backend/.venv'), 'bin/python');
  const docs = JSON.parse(execFileSync(python, ['-c', 'import json; from _cma_support import import_payload,pdf_bytes; print(json.dumps({"xlsx":import_payload(),"pdf":import_payload(pdf_bytes(),"cma.pdf")}))'], { env: { ...process.env, PYTHONPATH: `${root}/backend:${root}/backend/tests` }, encoding: 'utf8' }));
  const card = (await api('GET', '/cards?limit=200')).results.find(c => c.instrument_type === 'etf');
  assert(card, 'Serve un ETF nella fixture');
  const cleanupProjects = [], cleanupRuns = [], cleanupModels = [];
  const panel = page.locator('dialog.side-panel');
  const head = page.locator('.lab-band');
  const allocation = name => page.getByRole('region', { name: `Allocazione ${name}`, exact: true });
  async function capture(name) {
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const size = await page.evaluate(() => ({ width: innerWidth, scroll: document.documentElement.scrollWidth }));
    assert(size.scroll <= size.width, `CMA overflow ${name}: ${JSON.stringify(size)}`);
    await page.screenshot({ path: join(out, `cma-${name}.png`), fullPage: true });
    if (name.startsWith('results-')) await page.getByRole('region', { name: 'Proiezione del capitale', exact: true }).screenshot({ path: join(out, `cma-panel-${name}.png`) });
  }
  async function choose(scope, label, value) {
    const input = scope.getByRole('combobox', { name: label });
    await input.fill(value);
    await page.getByRole('option').filter({ hasText: value }).first().click();
  }
  async function tab(name) {
    await page.getByRole('navigation', { name: 'Viste del laboratorio' }).getByRole('button', { name: new RegExp(`^${name}`) }).click();
  }
  async function projectMenu(item) {
    await page.getByRole('button', { name: 'Altre azioni sul progetto', exact: true }).click();
    await page.getByRole('menuitem', { name: item }).click();
  }
  async function cardMenu(name, item) {
    await page.getByRole('button', { name: `Azioni · ${name}`, exact: true }).click();
    await page.getByRole('menuitem', { name: item }).click();
  }
  try {
    await page.setViewportSize({ width: 1440, height: 1000 });
    // L'importazione dell'edizione sta nel pannello laterale: dallo stato vuoto o dalle Ipotesi CMA.
    await page.goto(`${base}/models/construction?tab=assumptions`);
    await page.getByRole('button', { name: 'Importa edizione', exact: true }).click();
    const importer = panel.getByRole('region', { name: 'Importazione CMA' });
    const fileInput = importer.getByLabel('Matrice CMA', { exact: true });
    const read = panel.getByRole('button', { name: "Leggi e mostra l'anteprima", exact: true });
    await fileInput.setInputFiles({ name: 'cma.xlsx', mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', buffer: Buffer.from(docs.xlsx.content_base64, 'base64') });
    await importer.getByLabel('Data dei dati', { exact: true }).fill('2025-09-30');
    // Un file troppo grande annulla il precedente: niente da leggere né da conservare.
    await fileInput.setInputFiles({ name: 'too-large.xlsx', mimeType: 'application/octet-stream', buffer: Buffer.alloc(6 * 1024 * 1024 + 1) });
    await importer.getByText('Scegli un file fino a 6 MiB.', { exact: true }).waitFor();
    assert(await read.isDisabled(), 'Il file precedente non deve essere ancora leggibile');
    await fileInput.setInputFiles([]);
    assert(await read.isDisabled());
    await fileInput.setInputFiles({ name: 'cma.xlsx', mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', buffer: Buffer.from(docs.xlsx.content_base64, 'base64') });
    await read.click();
    const keep = panel.getByRole('button', { name: 'Conferma e conserva edizione', exact: true });
    await keep.waitFor();
    await capture('import-preview');
    await keep.click();
    await panel.waitFor({ state: 'detached' });

    // Nuovo progetto dal menu del titolo.
    await head.getByRole('button', { name: /: altri progetti$/ }).click();
    await page.getByRole('menuitem', { name: /Nuovo progetto/ }).click();
    if (await page.getByRole('alertdialog').isVisible()) await page.getByRole('button', { name: 'Lascia le modifiche', exact: true }).click();
    await panel.getByLabel('Nome del progetto', { exact: true }).fill('CMA E2E confronto');
    await panel.getByRole('button', { name: 'Crea progetto', exact: true }).click();
    if (await page.getByRole('alertdialog').isVisible()) await page.getByRole('button', { name: 'Lascia le modifiche', exact: true }).click();
    await head.getByRole('button', { name: 'Progetto CMA E2E confronto: altri progetti', exact: true }).waitFor();
    await head.getByText('non ancora salvato', { exact: true }).waitFor();

    const first = allocation('Allocazione A');
    for (const asset of ['Developed World Equity', 'Euro Government Bonds']) {
      await first.getByRole('button', { name: 'Classe di attivo', exact: true }).click();
      await choose(first, 'Classe da aggiungere a Allocazione A', asset);
    }
    await first.getByLabel('Peso Developed World Equity (%)', { exact: true }).fill('60');
    await first.getByLabel('Peso Euro Government Bonds (%)', { exact: true }).fill('40');
    await cardMenu('Allocazione A', 'Duplica');
    await cardMenu('Allocazione A · copia', 'Nome e costi');
    await panel.getByLabel("Nome dell'allocazione", { exact: true }).fill('Allocazione B');
    await panel.getByLabel('Costo annuo di Developed World Equity (%)', { exact: true }).fill('0,2');
    await panel.getByRole('button', { name: 'Applica', exact: true }).click();
    const second = allocation('Allocazione B');
    await second.getByLabel('Peso Developed World Equity (%)', { exact: true }).fill('80');
    await second.getByLabel('Peso Euro Government Bonds (%)', { exact: true }).fill('20');
    await second.getByText('in parte non considerato').waitFor();
    await head.getByRole('button', { name: 'Salva progetto', exact: true }).click();
    await page.getByRole('status').filter({ hasText: 'Progetto salvato' }).waitFor();
    const project = (await api('GET', '/construction/projects')).find(p => p.name === 'CMA E2E confronto');
    assert(project); cleanupProjects.push(project.id);
    assert.equal(project.allocations, 2);
    assert.equal((await api('GET', `/construction/projects/${project.id}`)).configuration.allocations[1].positions[0].annual_cost_pct, 0.2);

    // Verifica e simula in un passo, nel pannello laterale.
    await head.getByRole('button', { name: 'Verifica e simula', exact: true }).click();
    await panel.getByRole('region', { name: 'Pesi e costi del calcolo' }).waitFor();
    await panel.getByRole('button', { name: 'Avvia simulazione', exact: true }).click();
    await page.getByRole('region', { name: 'Proiezione del capitale', exact: true }).waitFor({ timeout: 60000 });
    const run = (await api('GET', '/construction/runs'))[0]; cleanupRuns.push(run.id);
    assert.equal(run.project_id, project.id);
    const original = await api('GET', `/construction/runs/${run.id}`);
    assert.equal(original.result.results.length, 6);
    assert.equal(original.result.paths, 10000);
    await head.getByText(/^Risultati del /).waitFor();
    // La riga del confronto sceglie allocazione e scenario del grafico.
    await page.getByRole('region', { name: 'Confronto di allocazioni e scenari' }).getByRole('button', { name: 'Allocazione B', exact: true }).last().click();
    assert.equal(await page.getByRole('group', { name: 'Allocazione', exact: true }).getByRole('button', { name: 'Allocazione B' }).getAttribute('aria-pressed'), 'true');
    const download = page.waitForEvent('download');
    await projectMenu(/Esporta il confronto/);
    assert((await download).suggestedFilename().endsWith('.csv'));
    for (const theme of themes(['light', 'dark'])) {
      await page.setViewportSize({ width: 1440, height: 1000 });
      await chooseTheme(page, theme === 'light' ? 'Chiaro' : 'Scuro');
      for (const width of widths([1440, 375, 320])) {
        await page.setViewportSize({ width, height: 1000 });
        await capture(`results-${width}-${theme}`);
      }
    }
    await page.setViewportSize({ width: 1440, height: 1000 });

    // Cambiare il progetto dopo il calcolo: i risultati vanno aggiornati; riprendere le ipotesi li riallinea.
    const history = page.getByRole('group', { name: 'Calcoli del progetto' });
    await history.getByText('Le ipotesi sono quelle del progetto.').waitFor();
    await tab('Allocazioni');
    await first.getByLabel('Peso Developed World Equity (%)', { exact: true }).fill('65');
    await head.getByText('Risultati da aggiornare', { exact: true }).waitFor();
    await page.getByText('Hai cambiato il progetto dopo il calcolo', { exact: false }).waitFor();
    await tab('Risultati');
    await history.getByRole('button', { name: 'Riprendi queste ipotesi', exact: true }).click();
    if (await page.getByRole('alertdialog').isVisible()) await page.getByRole('button', { name: 'Riprendi le ipotesi', exact: true }).click();
    await head.getByText(/^Risultati del /).waitFor();

    // Un secondo calcolo salva il progetto (65); dal calcolo precedente si riprendono le ipotesi (60).
    await tab('Allocazioni');
    await first.getByLabel('Peso Developed World Equity (%)', { exact: true }).fill('65');
    await first.getByLabel('Peso Euro Government Bonds (%)', { exact: true }).fill('35');
    await head.getByRole('button', { name: 'Verifica e simula', exact: true }).click();
    await panel.getByRole('button', { name: 'Salva e avvia simulazione', exact: true }).click();
    await history.getByText(/^L'ultimo di 2 calcoli/).waitFor({ timeout: 60000 });
    cleanupRuns.push((await api('GET', '/construction/runs'))[0].id);
    assert.equal((await api('GET', `/construction/projects/${project.id}`)).configuration.allocations[0].positions[0].weight_pct, 65);
    const picker = history.getByLabel('Calcolo mostrato', { exact: true });
    await picker.selectOption(run.id);
    await history.getByText('Stai guardando un calcolo precedente.').waitFor();
    await head.getByText(/^Risultati del /).waitFor();
    await history.getByRole('button', { name: 'Riprendi queste ipotesi', exact: true }).click();
    await head.getByText('Risultati da aggiornare', { exact: true }).waitFor();
    await head.getByRole('button', { name: 'Salva progetto', exact: true }).click();
    await page.getByRole('status').filter({ hasText: 'Progetto salvato' }).waitFor();

    // Alla riapertura torna il progetto dell'indirizzo con le ipotesi riprese; l'ultimo calcolo è del 65.
    await page.reload();
    await head.getByText('Risultati da aggiornare', { exact: true }).waitFor();
    await tab('Allocazioni');
    await first.getByLabel('Peso Developed World Equity (%)', { exact: true }).waitFor();
    assert.equal(await first.getByLabel('Peso Developed World Equity (%)', { exact: true }).inputValue(), '60');
    await head.getByText('Risultati da aggiornare', { exact: true }).waitFor();

    // Conflitto di revisione: la bozza resta, si salva come nuovo progetto.
    const saved = await api('GET', `/construction/projects/${project.id}`);
    await api('PUT', `/construction/projects/${project.id}`, { name: 'Aggiornato altrove', configuration: saved.configuration, expected_revision: saved.revision });
    await projectMenu('Rinomina il progetto');
    await panel.getByLabel('Nome del progetto', { exact: true }).fill('Bozza conservata');
    await panel.getByRole('button', { name: 'Rinomina', exact: true }).click();
    await head.getByRole('button', { name: 'Salva progetto', exact: true }).click();
    await page.getByRole('alert').filter({ hasText: 'modificato' }).waitFor();
    await head.getByRole('button', { name: 'Progetto Bozza conservata: altri progetti', exact: true }).waitFor();
    await page.getByRole('alert').getByRole('button', { name: 'Ricarica il progetto salvato' }).waitFor();
    await projectMenu('Salva come nuovo progetto');
    await page.getByRole('status').filter({ hasText: 'Salvato come nuovo progetto' }).waitFor();
    cleanupProjects.push((await api('GET', '/construction/projects')).find(p => p.name === 'Bozza conservata').id);

    // Un'allocazione per strumenti: associazione dalla pillola, poi un modello.
    await page.getByRole('region', { name: 'Nuova allocazione' }).getByRole('button', { name: 'Per strumenti', exact: true }).click();
    const third = allocation('Allocazione C');
    await third.getByRole('button', { name: 'Strumento', exact: true }).click();
    await choose(third, 'Strumento da aggiungere a Allocazione C', card.name);
    await third.getByLabel(`Peso ${card.name} (%)`, { exact: true }).fill('100');
    await third.getByText('Da associare', { exact: true }).waitFor();
    await third.getByRole('button', { name: `Associazione di ${card.name}`, exact: true }).click();
    await panel.getByLabel('Classe 1', { exact: true }).selectOption('developed-world-equity');
    await panel.getByLabel('Ho verificato benchmark, copertura del cambio e assenza di leva', { exact: true }).check();
    await panel.getByRole('button', { name: 'Conserva associazione', exact: true }).click();
    await panel.waitFor({ state: 'detached' });
    await third.getByText('Developed World Equity', { exact: true }).waitFor();
    await cardMenu('Allocazione C', 'Crea modello');
    const created = page.getByRole('link', { name: 'Apri il modello creato', exact: true });
    await created.waitFor();
    const createdId = (await created.getAttribute('href')).split('/').pop(); cleanupModels.push(createdId);
    assert.equal((await api('GET', `/portfolios/${createdId}`)).positions[0].weight_pct, 100);

    // Dalla classe allo strumento: la variante usa l'associazione appena salvata.
    await cardMenu('Allocazione A', 'Crea variante per strumenti');
    for (const asset of ['Developed World Equity', 'Euro Government Bonds']) await choose(panel, new RegExp(`^Strumento per ${asset}`), card.name);
    await panel.getByRole('button', { name: 'Crea variante', exact: true }).click();
    const variant = allocation('Allocazione A · strumenti');
    assert.equal(await variant.getByLabel(`Peso ${card.name} (%)`, { exact: true }).inputValue(), '100');
    await variant.getByText('Developed World Equity', { exact: true }).waitFor();
    assert.equal(await page.getByRole('region', { name: 'Nuova allocazione' }).count(), 0, 'Al massimo quattro allocazioni');

    // Scenari e ipotesi.
    await tab('Scenari');
    await page.getByRole('button', { name: /Nuovo scenario/ }).click();
    await page.getByRole('region', { name: 'Scenario Scenario 4', exact: true }).waitFor();
    await cardMenu('Scenario 4', 'Rimuovi scenario');
    assert.equal(await page.getByRole('region', { name: 'Scenario Scenario 4', exact: true }).count(), 0);
    await tab('Ipotesi CMA');
    await page.getByRole('region', { name: 'Correlazioni CMA conservate' }).waitFor();
    await capture('assumptions');

    // Un'altra edizione e il PDF non riscrivono un calcolo precedente.
    const pdfPreview = await api('POST', '/cma/import/preview', docs.pdf);
    await api('POST', '/cma/import', { ...docs.pdf, preview_token: pdfPreview.preview_token });
    assert.deepEqual((await api('GET', `/construction/runs/${run.id}`)).snapshot, original.snapshot);
    console.log('PASS CMA: import XLSX/PDF, progetto dal menu, 2 allocazioni, 3 scenari, verifica e simula, risultati da aggiornare, conflitto, associazione, variante, modello, export');
  } catch (error) {
    await page.screenshot({ path: join(out, 'cma-failure.png'), fullPage: true });
    throw error;
  } finally {
    for (const id of cleanupModels) await api('DELETE', `/portfolios/${id}`);
    for (const id of cleanupRuns) await api('DELETE', `/construction/runs/${id}`);
    for (const id of cleanupProjects) { const p = await api('GET', `/construction/projects/${id}`); await api('DELETE', `/construction/projects/${id}?expected_revision=${p.revision}`); }
  }
}
