/**
 * Segnaposto di caricamento con l'ingombro di ciò che arriverà: tessere in
 * cima, un grafico, righe di tabella. La scritta "Caricamento." aveva l'altezza
 * di una riga, e all'arrivo dei dati la pagina saltava: qui il posto è già
 * apparecchiato. Le tessere riusano la StatGrid vera, così l'ingombro è quello
 * vero per costruzione.
 */
export default function PageSkeleton({
  tiles = 4,
  chart = false,
  rows = 4
}: {
  tiles?: number;
  chart?: boolean;
  rows?: number;
}) {
  return (
    <div className="panel-surface" role="status" aria-label="Caricamento">
      <div className="stat-grid" aria-hidden="true">
        {Array.from({ length: tiles }, (_, index) => (
          <div key={index}>
            <span className="skeleton skeleton-label" />
            <span className="skeleton skeleton-value" />
          </div>
        ))}
      </div>
      {chart ? <div className="skeleton skeleton-chart" aria-hidden="true" /> : null}
      {rows > 0 ? (
        <div className="skeleton-rows" aria-hidden="true">
          {Array.from({ length: rows }, (_, index) => (
            <span className="skeleton skeleton-row" key={index} />
          ))}
        </div>
      ) : null}
    </div>
  );
}
