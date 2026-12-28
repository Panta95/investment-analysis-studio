import { useState } from "react";

import Icon from "../../components/ui/Icon";
import { heatStyle as heat } from "../../components/ui/Heat";
import { Card } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import Switch from "../../components/ui/Switch";
import { formatDate, formatNumber, formatPercent } from "../../lib/format";
import type { CmaEdition, CmaSummary } from "../../types/construction";

/**
 * Ipotesi CMA: la scelta dell'edizione da consultare, la tabella delle classi e
 * le correlazioni come mappa di colore; l'importazione (amministratore) apre il
 * pannello laterale.
 */
export default function AssumptionsTab({ catalog, edition, projectEditionId, used, isAdmin, onEdition, onImport }: {
  catalog: CmaSummary[];
  edition: CmaEdition;
  projectEditionId?: string;
  /** Le classi che il progetto usa: la mappa parte da quelle. */
  used: Set<string>;
  isAdmin: boolean;
  onEdition: (id: string) => void;
  onImport: () => void;
}) {
  const ownEdition = edition.id === projectEditionId;
  const [onlyUsed, setOnlyUsed] = useState(used.size > 1);
  const filter = ownEdition && onlyUsed && used.size > 1;
  const indices = edition.assets.map((asset, index) => ({ asset, index }))
    .filter(({ asset }) => asset.group !== "excluded" && (!filter || used.has(asset.id)));

  return <>
    <Card title="Ipotesi dell'edizione" aside={<>
      <select className="select-compact" aria-label="Edizione" value={edition.id} onChange={(event) => onEdition(event.target.value)}>
        {catalog.map((item) => <option key={item.id} value={item.id}>{item.name} · dati al {formatDate(item.as_of)}{item.id === projectEditionId ? " · del progetto" : ""}</option>)}
      </select>
      {isAdmin ? <button type="button" className="button button-small" onClick={onImport}><Icon name="download" />Importa edizione</button> : null}
    </>}>
      <p className="card-lead">Rendimenti nominali in euro prima dei costi, orizzonte 10–15 anni, fonte <a href={edition.source_url} target="_blank" rel="noreferrer">J.P. Morgan</a>. Le edizioni sono conservate come importate: una nuova edizione non cambia i progetti già salvati.{ownEdition ? "" : " Il progetto aperto usa un'altra edizione."}</p>
      <div className="table-wrap" role="region" tabIndex={0} aria-label="Ipotesi CMA conservate">
        <table className="data-table">
          <thead><tr><th>Classe di attivo</th><th className="num">Rendimento composto</th><th className="num">Rendimento aritmetico</th><th className="num">Volatilità</th><th>Copertura del cambio</th></tr></thead>
          <tbody>{edition.assets.map((asset) => <tr key={asset.id} className={asset.group === "excluded" ? "row-off" : undefined}>
            <td><b>{asset.name}</b>{asset.group === "excluded" ? <> <Pill plain>esclusa</Pill></> : asset.group === "inflation" ? <> <Pill plain>inflazione</Pill></> : null}
              {asset.benchmark && asset.benchmark !== asset.name ? <span className="sub">{asset.benchmark}</span> : null}</td>
            <td className="num figure">{formatPercent(asset.compound_pct)}</td>
            <td className="num figure">{formatPercent(asset.arithmetic_pct)}</td>
            <td className="num figure">{formatPercent(asset.volatility_pct)}</td>
            <td className="small">{asset.hedging}</td>
          </tr>)}</tbody>
        </table>
      </div>
    </Card>
    <Card title="Correlazioni" aside={<>
      {ownEdition && used.size > 1 ? <Switch checked={onlyUsed} onChange={setOnlyUsed}>Solo le classi del progetto</Switch> : null}
      <span className="small muted">verde: si muovono insieme · rosso: in senso opposto</span>
    </>}>
      <div className="table-wrap" role="region" tabIndex={0} aria-label="Correlazioni CMA conservate">
        <table className="lab-heat">
          <thead><tr><th />{indices.map(({ asset }) => <th key={asset.id} scope="col"><span>{asset.name}</span></th>)}</tr></thead>
          <tbody>{indices.map(({ asset, index }) => <tr key={asset.id}>
            <th scope="row">{asset.name}</th>
            {indices.map(({ asset: other, index: column }) => {
              const value = edition.correlation[index][column];
              return <td key={other.id} style={heat(value)} title={`${asset.name} · ${other.name}: ${formatNumber(value, 2)}`}>{value >= 0.999 ? "1" : formatNumber(value, 2)}</td>;
            })}
          </tr>)}</tbody>
        </table>
      </div>
      <p className="note">Se la matrice ridotta alle classi usate non è valida, Verifica e simula propone una rettifica numerica e chiede di accettarla prima del calcolo.</p>
    </Card>
  </>;
}
