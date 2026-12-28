import type { CategoryDonut, CompositionDonuts } from "../lib/modelAllocation";
import { colorMapForKeys } from "./charts/chartUtils";
import DonutChart from "./charts/DonutChart";
import { INSTRUMENTS_UNIT } from "./charts/donutSlices";
import { weightLabel } from "./GroupedPositions";

// Nove strumenti piu' 'Altre': quanti ne distinguono i dieci colori della palette.
const MAX_INSTRUMENT_SLICES = 9;

/** Una composizione per categorie come ciambelle: la stessa delle barre. */
export default function ModelCompositionDonuts({ donuts }: { donuts: CompositionDonuts }) {
  // Un colore per strumento, uguale nella ciambella degli strumenti e in quella della sua categoria.
  const instrumentColors = colorMapForKeys(donuts.instruments.map(i => i.label));
  const categoryColors = colorMapForKeys(donuts.categories.map(c => c.label));
  const groups = donuts.groups.map(g => ({ ...g, items: g.items.filter(i => i.weight > 0) }));
  const charts = groups.filter(g => g.items.length > 1);
  const singles = groups.filter(g => g.items.length < 2);
  const title = (g: CategoryDonut) => `${g.name} · ${weightLabel(g.weight)} del portafoglio`;
  return <div className="model-donuts">
    <div className="snapshot-exposure-grid">
      <DonutChart title="Categorie" items={donuts.categories} colorByLabel={categoryColors} unit={INSTRUMENTS_UNIT}
        centerLabel="del portafoglio" emptyMessage="Nessuna categoria con peso." />
      <DonutChart title="Strumenti" items={donuts.instruments} colorByLabel={instrumentColors} maxSlices={MAX_INSTRUMENT_SLICES}
        centerLabel="del portafoglio" emptyMessage="Nessuno strumento attivo." />
    </div>
    {charts.length > 0 && <div className="snapshot-exposure-grid model-donut-groups">
      {charts.map(g => <DonutChart key={g.id} title={title(g)} items={g.items} colorByLabel={instrumentColors} maxSlices={MAX_INSTRUMENT_SLICES}
        unit={INSTRUMENTS_UNIT} centerLabel="della categoria" />)}
    </div>}
    {/* Un anello pieno non dice niente: con un solo strumento basta una riga. */}
    {singles.length > 0 && <ul className="model-donut-singles">
      {singles.map(g => <li key={g.id}><strong>{title(g)}</strong>
        <span>{g.items.length ? `un solo strumento: ${g.items[0].label}, 100% della categoria` : "nessuno strumento con peso"}</span></li>)}
    </ul>}
  </div>;
}
