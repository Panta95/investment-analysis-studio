/** Keep the object URL alive until the browser has started the download. */
export function downloadText(content: string, filename: string, type = "application/json") {
  const url = URL.createObjectURL(new Blob([content], { type }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  try { link.click(); }
  finally { setTimeout(() => URL.revokeObjectURL(url), 1000); }
}

export function downloadJson(content: unknown, filename: string) {
  downloadText(JSON.stringify(content, null, 2), filename);
}

type CsvValue = string | number | null | undefined;

/** Testo CSV con ogni cella tra virgolette. Il testo che un foglio di calcolo
 *  eseguirebbe come formula (=, +, -, @ all'inizio) è preceduto da un apostrofo;
 *  i numeri restano numeri, anche negativi. */
export function toCsv(rows: CsvValue[][], { separator = ",", bom = false } = {}): string {
  const cell = (value: CsvValue) => {
    const text = value == null ? "" : typeof value === "string" && /^[=+\-@\t\r]/.test(value) ? `'${value}` : String(value);
    return `"${text.replaceAll('"', '""')}"`;
  };
  return (bom ? "\ufeff" : "") + rows.map(row => row.map(cell).join(separator)).join("\r\n");
}
