/** "?a=1&b=2", o la stringa vuota se non c'è nessun parametro. */
export function querySuffix(params: URLSearchParams): string {
  const query = params.toString();
  return query ? `?${query}` : "";
}
