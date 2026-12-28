import CollapsiblePanel from "./CollapsiblePanel";
import { formatNumber, formatWeight } from "../lib/format";

interface LeverageItem {
  label: string;
  weight: number;
}

/**
 * Classi di attivo con la leva: barre e non ciambella, perche' le parti sommano
 * oltre il 100% e il finanziamento e' negativo. Una ciambella dovrebbe tacere
 * l'una o l'altra cosa, che sono proprio quelle da vedere.
 */
export default function LeverageBars({
  title,
  items,
  financing,
  colorByLabel
}: {
  title: string;
  items: LeverageItem[];
  /** Il finanziamento implicito, come numero positivo: 50 per NTSG. */
  financing: number;
  colorByLabel?: Record<string, string>;
}) {
  const gross = items.reduce((sum, item) => sum + item.weight, 0);
  const net = gross - financing;
  // Le barre sono in scala sul 100% del capitale, come nelle liste: una classe
  // al 60% occupa piu' di meta' riga anche quando il totale e' 150.
  const width = (weight: number) =>
    `${Math.min(Math.max(weight, 0.6), 100).toFixed(2)}%`;
  return (
    <CollapsiblePanel
      panelId={`leverage-${title}`}
      className="snapshot-exposure-block"
      title={title}
      summary={`leva ${formatNumber(net > 0 ? gross / net : 1, 2)}×`}
    >
      <div className="exposure-list">
        {items.map((item) => (
          <div className="exposure-item" key={item.label}>
            <div>
              <span>{item.label}</span>
              <strong>{formatWeight(item.weight)}</strong>
            </div>
            <div className="exposure-bar" aria-hidden="true">
              <span
                style={{
                  width: width(item.weight),
                  background: colorByLabel?.[item.label]
                }}
              />
            </div>
          </div>
        ))}
        <div className="exposure-item">
          <div>
            <span>Finanziamento implicito</span>
            <strong>{formatWeight(-financing)}</strong>
          </div>
          <div className="exposure-bar is-negative" aria-hidden="true">
            <span style={{ width: width(financing) }} />
          </div>
        </div>
      </div>
      <p className="muted-paragraph">
        Esposizione lorda {formatWeight(gross)}, netta {formatWeight(net)}: il
        finanziamento è il nozionale dei futures che il fondo non paga, e il suo
        costo è già nel prezzo.
      </p>
    </CollapsiblePanel>
  );
}
