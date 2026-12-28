// Confronta due campagne di screenshot: quella di riferimento e quella nuova.
//
// Serve a rispondere a "questa modifica ha cambiato qualcosa che non volevo?".
// L'ispezione a occhio di quaranta immagini non la fa nessuno, quindi non la si
// faceva: qui la macchina dice *quali* pagine sono cambiate e di quanto, e per
// ognuna scrive un'immagine con i pixel diversi evidenziati.
//
// Uso (PowerShell), dopo aver fatto due campagne:
//   npm run shoot            # la nuova, in output/
//   npm run diff             # confronta output-baseline/ con output/
//
// Variabili d'ambiente:
//   BASELINE_DIR  default output-baseline
//   OUT_DIR       default output          (la campagna nuova)
//   DIFF_DIR      default output-diff     (dove finiscono le immagini evidenziate)
//   THRESHOLD     default 0.1             (sensibilita' per pixel, 0-1)

import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";

import pixelmatch from "pixelmatch";
import { PNG } from "pngjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const BASELINE = join(HERE, process.env.BASELINE_DIR || "output-baseline");
const CURRENT = join(HERE, process.env.OUT_DIR || "output");
const DIFF = join(HERE, process.env.DIFF_DIR || "output-diff");
const THRESHOLD = Number(process.env.THRESHOLD || 0.1);

if (!existsSync(BASELINE)) {
  console.error(
    `Manca la campagna di riferimento in ${BASELINE}.\n` +
      "Fanne una prima della modifica (rinomina output/ in output-baseline/), " +
      "poi rilancia gli screenshot e confronta."
  );
  process.exit(1);
}
if (!existsSync(CURRENT)) {
  console.error(`Manca la campagna nuova in ${CURRENT}. Lancia prima: npm run shoot`);
  process.exit(1);
}

const pngs = (dir) => readdirSync(dir).filter((file) => file.endsWith(".png"));
const baseline = new Set(pngs(BASELINE));
const current = new Set(pngs(CURRENT));

mkdirSync(DIFF, { recursive: true });

const changed = [];
const identical = [];
const resized = [];

for (const name of [...current].sort()) {
  if (!baseline.has(name)) continue;
  const before = PNG.sync.read(readFileSync(join(BASELINE, name)));
  const after = PNG.sync.read(readFileSync(join(CURRENT, name)));

  // Pagine piu' lunghe o piu' corte: pixelmatch pretende la stessa dimensione, e
  // comunque un'altezza diversa E' gia' la notizia (e' cambiato il contenuto).
  if (before.width !== after.width || before.height !== after.height) {
    resized.push(
      `${name}: ${before.width}x${before.height} -> ${after.width}x${after.height}`
    );
    continue;
  }

  const diff = new PNG({ width: after.width, height: after.height });
  const pixels = pixelmatch(
    before.data,
    after.data,
    diff.data,
    after.width,
    after.height,
    { threshold: THRESHOLD }
  );
  if (!pixels) {
    identical.push(name);
    continue;
  }
  const file = join(DIFF, name);
  writeFileSync(file, PNG.sync.write(diff));
  const share = (pixels / (after.width * after.height)) * 100;
  changed.push({ name, pixels, share, file });
}

// In cima le pagine cambiate di piu': sono quelle da guardare per prime.
changed.sort((a, b) => b.share - a.share);

const onlyBefore = [...baseline].filter((name) => !current.has(name)).sort();
const onlyAfter = [...current].filter((name) => !baseline.has(name)).sort();

console.log(`\nConfronto ${BASELINE}  ->  ${CURRENT}\n`);
if (changed.length) {
  console.log(`Cambiate (${changed.length}):`);
  for (const item of changed) {
    console.log(
      `  ${item.name.padEnd(40)} ${item.share.toFixed(2).padStart(6)}% dei pixel  -> ${item.file}`
    );
  }
}
if (resized.length) {
  console.log(`\nDimensione diversa (${resized.length}) - la pagina si e' allungata o accorciata:`);
  for (const item of resized) console.log(`  ${item}`);
}
if (onlyAfter.length) {
  console.log(`\nNuove (${onlyAfter.length}):`);
  for (const name of onlyAfter) console.log(`  ${name}`);
}
if (onlyBefore.length) {
  console.log(`\nSparite (${onlyBefore.length}):`);
  for (const name of onlyBefore) console.log(`  ${name}`);
}
console.log(`\nIdentiche: ${identical.length}`);

if (!changed.length && !resized.length && !onlyBefore.length && !onlyAfter.length) {
  console.log("Nessuna differenza: la grafica non e' cambiata.");
}
