/** Le categorie in una barra a pila, con il peso nel nome accessibile. In
 *  esposizione sommano oltre 100: la barra resta sul loro totale. */
export default function CategoryBar({ parts, label, thin = false }: {
  parts: { key: string; label: string; value: number; color: string }[];
  label: string;
  thin?: boolean;
}) {
  const total = parts.reduce((sum, part) => sum + Math.max(part.value, 0), 0);
  return <div className={`stack-bar${thin ? " stack-bar-thin" : ""}`} role="img"
    aria-label={`${label}: ${parts.map((part) => `${part.label} ${part.value.toLocaleString("it-IT", { maximumFractionDigits: 1 })} %`).join(", ")}`}>
    {total > 0 ? parts.filter((part) => part.value > 0).map((part) =>
      <span key={part.key} style={{ width: `${(part.value / total) * 100}%`, background: part.color }} />) : null}
  </div>;
}
