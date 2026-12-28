"""Una scheda nuova contro quelle esistenti: stesso strumento, altro listing o conflitto."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.services.instrument_card_profiles import has_value

Conflict = tuple[str, str, list[dict[str, Any]]]


@dataclass(frozen=True)
class _Matches:
    """Le schede esistenti che condividono un identificativo con quella chiesta."""

    requested: dict[str, Any]
    kind: str
    security_id: str
    isin: list[dict[str, Any]]
    security: list[dict[str, Any]]
    yahoo: list[dict[str, Any]]

    @classmethod
    def of(
        cls, requested: dict[str, Any], candidates: list[dict[str, Any]]
    ) -> _Matches:
        def same(field: str) -> list[dict[str, Any]]:
            wanted = _identity_key(requested.get(field))
            return [
                c
                for c in candidates
                if wanted and _identity_key(c.get(field)) == wanted
            ]

        return cls(
            requested=requested,
            kind=str(requested.get("instrument_type") or "etf"),
            security_id=_identity_key(requested.get("morningstar_security_id")),
            isin=same("isin"),
            security=same("morningstar_security_id"),
            yahoo=same("yahoo_symbol"),
        )

    def hard_conflicts(self) -> list[dict[str, Any]]:
        """Lo stesso identificativo di listing su uno strumento diverso."""
        conflicts = [
            card
            for card in [*self.security, *self.yahoo]
            if _identifiers_disagree_on_instrument(self.requested, card)
        ]
        conflicts.extend(
            card
            for card in self.isin
            if not _compatible_instrument_types(
                self.kind, str(card.get("instrument_type") or "etf")
            )
        )
        return _unique_cards(conflicts)


_EXISTS = "exact_listing_exists"
_OTHER_LISTING = "same_instrument_other_listing"


def classify_creation_conflict(
    requested: dict[str, Any],
    candidates: list[dict[str, Any]],
) -> Conflict | None:
    if not candidates:
        return None
    matches = _Matches.of(requested, candidates)
    hard_conflicts = matches.hard_conflicts()
    if hard_conflicts:
        return (
            "listing_identifier_conflict",
            "L'identificativo del listing è già associato a uno strumento diverso.",
            hard_conflicts,
        )
    if matches.security:
        return (
            _EXISTS,
            "Questo listing è già presente.",
            _unique_cards(matches.security),
        )
    if matches.kind == "bond" and matches.isin:
        return (
            _EXISTS,
            "Questa obbligazione è già presente: per le obbligazioni l'ISIN è univoco.",
            matches.isin,
        )
    # Un certificato sta su un mercato solo -- SeDeX oppure Cert-X, mai
    # entrambi -- quindi non esiste il "secondo listing" che per un ETF e'
    # legittimo: lo stesso ISIN due volte e' un doppione.
    if matches.kind == "certificate" and matches.isin:
        return (
            _EXISTS,
            "Questo certificato è già presente: per i certificati l'ISIN è univoco.",
            matches.isin,
        )
    if matches.kind == "index":
        return _index_conflict(matches)
    if matches.kind == "stock":
        return _stock_conflict(matches)
    if matches.kind in {"etf", "fund"}:
        return _fund_conflict(matches)
    return None


def _index_conflict(matches: _Matches) -> Conflict | None:
    exact = [c for c in matches.yahoo if str(c.get("instrument_type") or "") == "index"]
    if exact:
        return (_EXISTS, "Questo indice è già presente.", _unique_cards(exact))
    return None


def _stock_conflict(matches: _Matches) -> Conflict | None:
    if matches.yahoo:
        return (
            _EXISTS,
            "Questo listing azionario è già presente.",
            _unique_cards(matches.yahoo),
        )
    if matches.isin:
        return (
            _OTHER_LISTING,
            "Hai già questa azione con un altro ticker o mercato. Vuoi aggiungere anche questo listing?",
            matches.isin,
        )
    return None


def _fund_conflict(matches: _Matches) -> Conflict | None:
    """ETF e fondi: il securityID ha precedenza. Yahoo e la firma composta servono
    solo quando almeno una delle due schede non ha il securityID."""
    requested = matches.requested
    if not matches.security_id and matches.yahoo:
        return (_EXISTS, "Questo listing è già presente.", _unique_cards(matches.yahoo))
    signature = _fallback_listing_signature(requested)
    exact_fallback = [
        card
        for card in matches.isin
        if signature[1]
        and _fallback_listing_signature(card) == signature
        and (
            not matches.security_id
            or not _identity_key(card.get("morningstar_security_id"))
        )
    ]
    if exact_fallback:
        return (
            _EXISTS,
            "Questo listing è già presente.",
            _unique_cards(exact_fallback),
        )
    if not matches.isin:
        return None
    if not any(
        has_value(requested.get(field))
        for field in ("morningstar_security_id", "yahoo_symbol", "canonical_symbol")
    ):
        return (
            _EXISTS,
            "Questo strumento è già presente e il nuovo listing non ha un identificativo distinto.",
            matches.isin,
        )
    return (
        _OTHER_LISTING,
        "Hai già questo ETF o fondo su un altro mercato o in un'altra valuta. Vuoi aggiungere anche questo listing?",
        matches.isin,
    )


def _identifiers_disagree_on_instrument(
    requested: dict[str, Any], existing: dict[str, Any]
) -> bool:
    requested_isin = _identity_key(requested.get("isin"))
    existing_isin = _identity_key(existing.get("isin"))
    if requested_isin and existing_isin:
        return requested_isin != existing_isin
    requested_type = str(requested.get("instrument_type") or "etf")
    existing_type = str(existing.get("instrument_type") or "etf")
    return not _compatible_instrument_types(requested_type, existing_type)


def _compatible_instrument_types(left: str, right: str) -> bool:
    if left in {"etf", "fund"} and right in {"etf", "fund"}:
        return True
    return left == right


def _fallback_listing_signature(card: dict[str, Any]) -> tuple[str, str, str, str]:
    return (
        _identity_key(card.get("isin")),
        _identity_key(card.get("canonical_symbol") or card.get("yahoo_symbol")),
        _identity_key(card.get("exchange")),
        _identity_key(card.get("currency")),
    )


def card_conflict_summary(card: dict[str, Any]) -> dict[str, Any]:
    return {
        field: card.get(field)
        for field in (
            "id",
            "name",
            "instrument_type",
            "isin",
            "canonical_symbol",
            "yahoo_symbol",
            "morningstar_security_id",
            "exchange",
            "currency",
        )
    }


def _unique_cards(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for card in cards:
        identity = str(card.get("id") or id(card))
        if identity in seen:
            continue
        seen.add(identity)
        result.append(card)
    return result


def _identity_key(value: Any) -> str:
    return str(value or "").strip().upper()
