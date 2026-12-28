import type { InstrumentCardConflictDetail } from "../types/instrument";

const CONFLICT_CODES = new Set([
  "exact_listing_exists",
  "same_instrument_other_listing",
  "listing_identifier_conflict"
]);

export function parseInstrumentCardConflict(
  status: number,
  detail: unknown
): InstrumentCardConflictDetail | null {
  if (status !== 409 || !detail || typeof detail !== "object") return null;
  if (!("code" in detail) || !("message" in detail) || !("existing_cards" in detail)) {
    return null;
  }
  if (
    typeof detail.code !== "string" ||
    !CONFLICT_CODES.has(detail.code) ||
    typeof detail.message !== "string" ||
    !Array.isArray(detail.existing_cards)
  ) {
    return null;
  }
  return detail as unknown as InstrumentCardConflictDetail;
}
