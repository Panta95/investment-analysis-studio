export function validManualPrice(value: string, instrumentType: string): boolean {
  if (!value.trim()) return false;
  const price = Number(value);
  return Number.isFinite(price) && (price > 0 || (price === 0 && ["bond", "certificate"].includes(instrumentType)));
}
