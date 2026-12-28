import Icon from "../../components/ui/Icon";
import { Card } from "../../components/ui/Layout";
import { formatDate, formatDateTime } from "../../lib/format";
import type { FactorDataOverview, FactorSeries } from "../../types/factors";
import { SOURCES, isStale, sourceState, type PublicSource } from "./model";

/** Le fonti pubbliche: cosa contengono, fin dove arrivano i dati, quando sono cambiati. */
export default function SourcesCard({ series, overview, busy, canRefresh, onRefresh }: {
  series: FactorSeries[];
  overview: FactorDataOverview | null;
  busy: string;
  canRefresh: (source: PublicSource) => boolean;
  onRefresh: (source: PublicSource) => void;
}) {
  return <Card title="Fonti pubbliche" aside="si aggiornano solo quando lo chiedi" className="fd-sources">
    <div className="table-wrap"><table className="data-table">
      <thead><tr><th>Fonte</th><th>Cosa contiene</th><th>Frequenza e valuta</th><th>Dati fino al</th><th>Ultima revisione</th><th aria-label="Azioni" /></tr></thead>
      <tbody>{SOURCES.map((source) => {
        const state = sourceState(source, series, overview);
        const stale = isStale(state.end, source.daily);
        return <tr key={source.id}>
          <td><b>{source.name}</b></td>
          <td className="small">{source.contents}</td>
          <td className="small">{source.frequency}</td>
          <td className={`small figure${stale ? " fd-stale" : ""}`}>{state.end ? formatDate(state.end) : "mai scaricati"}{stale ? <span className="sub">vecchi</span> : null}</td>
          <td className="small figure">{state.updated ? formatDateTime(state.updated) : "—"}</td>
          <td className="num">{canRefresh(source)
            ? <button type="button" className="button button-small" disabled={Boolean(busy)} aria-label={`Aggiorna ${source.name}`} onClick={() => onRefresh(source)}>
              <Icon name="refresh" size={12} />{busy === source.id ? "Aggiornamento…" : "Aggiorna"}</button>
            : null}</td>
        </tr>;
      })}</tbody>
    </table></div>
    <p className="note">French pubblica rendimenti di ricerca in dollari, non prezzi di ETF: restano in USD e un'analisi in euro non li converte da sola. L'€STR esiste dal 2019 e non viene allungato all'indietro. Il cambio USD/EUR è quello dei conti e dei prezzi dell'app.</p>
  </Card>;
}
