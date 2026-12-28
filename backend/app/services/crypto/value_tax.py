"""Imposta sul valore delle cripto-attivita' e prospetto per contenitore (giro C8).

Un contenitore e' una riga del quadro W (RW nel modello Redditi): le venue con lo
stesso «contenitore della dichiarazione», o la venue da sola se non ne ha uno. Il
contenitore puo' cambiare dal 1° gennaio di un anno (storia della venue): i saldi
si tengono per venue e ogni anno si raggruppano con i contenitori di quell'anno.
Regole in docs/technical/cripto.md §6, con la risposta dell'utente del 14/11/2026:

- **posseduto**: dal 1° gennaio se a fine anno precedente c'era un saldo in cripto,
  altrimenti dal giorno della prima operazione che porta cripto nel contenitore
  (gli euro da soli non lo aprono); se si svuota, fino al giorno in cui si svuota;
- **valore finale**: al 31/12 ai prezzi di chiusura, o all'ultimo giorno di possesso
  se si e' svuotato prima; arrotondato all'euro. Restano fuori gli euro (non sono
  cripto-attivita'), le quote di pool (non hanno valore proprio) e gli asset senza
  prezzo, con un avviso. Nell'anno in corso e' una stima ai prezzi di oggi;
- **valore iniziale**, come nell'Excel: il valore finale dell'anno prima (quello
  dichiarato, se l'anno e' chiuso) piu' gli euro spesi in acquisti nell'anno. Se
  le venue del contenitore sono cambiate da un anno all'altro, quel finale non
  esiste: si valutano ai prezzi del 31/12 le cripto con cui il contenitore apre;
- **imposta**: valore finale x 2 per mille x giorni / giorni dell'anno; dove il bollo
  lo trattiene l'intermediario (marcatura della venue) non c'e' niente da versare.

Il calcolo e' puro: operazioni, venue, asset e prezzi arrivano da fuori.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from zoneinfo import ZoneInfo

ZERO = Decimal(0)
RATE = Decimal("0.002")
#: Sotto questa quantita' un saldo e' polvere dei decimali, non un possesso.
EMPTY = Decimal("1e-8")
_ROME = ZoneInfo("Europe/Rome")
_CENT = Decimal("0.01")

PriceOn = Callable[[dict[str, Any], date], Decimal | None]
PriceNow = Callable[[dict[str, Any]], Decimal | None]


@dataclass
class Row:
    """Una riga del prospetto: un contenitore in un anno."""

    container: str
    held_from_start: bool = False
    first_day: date | None = None
    emptied_day: date | None = None
    holdings: dict[str, Decimal] = field(default_factory=dict)
    invested: Decimal = ZERO


def year_start(year: int) -> str:
    """Il 1° gennaio alle 00:00 ora italiana, come istante UTC del registro."""
    moment = datetime.combine(date(year, 1, 1), time(), tzinfo=_ROME)
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_day(at: str) -> date:
    return (
        datetime.fromisoformat(str(at).replace("Z", "+00:00")).astimezone(_ROME).date()
    )


def container_of(venue: dict[str, Any], year: int | None = None) -> str:
    """Il contenitore della venue in un anno: l'ultimo cambio fino a quell'anno.

    Senza anno, o senza cambi, vale il contenitore «dall'inizio»; un cambio con
    contenitore vuoto fa della venue una riga a se'.
    """
    current = venue.get("tax_container")
    if year is not None:
        for change in venue.get("container_history") or []:
            if int(change["from_year"]) <= year:
                current = change.get("container")
    return str(current or venue.get("name") or "").strip()


def round_euro(value: Decimal) -> Decimal:
    return value.quantize(Decimal(1), rounding=ROUND_HALF_UP)


def pool_shares(operations: list[dict[str, Any]]) -> set[str]:
    """Le quote di pool: gli asset che entrano in un deposito in pool."""
    return {
        str(leg["asset_id"])
        for op in operations
        if op.get("subtype") == "pool_deposit"
        for leg in op["legs"]
        if leg.get("role") == "in"
    }


def _declared_containers(row: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    data = (row or {}).get("data") or {}
    return {
        str(item.get("container")): item
        for item in data.get("containers") or []
        if item.get("container")
    }


def _declared_final(item: dict[str, Any]) -> Decimal | None:
    for key in ("final_value_rounded", "final_value"):
        if item.get(key) not in (None, ""):
            return round_euro(Decimal(str(item[key])))
    return None


def compute(
    *,
    operations: list[dict[str, Any]],
    venues: dict[str, dict[str, Any]],
    assets: dict[str, dict[str, Any]],
    years: list[int],
    declared: dict[int, dict[str, Any]],
    today: date,
    price_on: PriceOn,
    price_now: PriceNow,
) -> dict[int, dict[str, Any]]:
    """Il prospetto di ogni anno richiesto, dal piu' vecchio.

    `operations` e' il registro intero in ordine d'istante; `declared` gli anni
    congelati (dall'Excel o chiusi nell'app), per il dichiarato e per il valore
    iniziale dell'anno dopo.
    """
    pools = pool_shares(operations)

    def crypto(asset_id: str) -> bool:
        asset = assets.get(asset_id)
        return bool(asset) and asset["kind"] != "fiat" and asset_id not in pools

    def euro(asset_id: str) -> bool:
        asset = assets.get(asset_id) or {}
        return asset.get("kind") == "fiat" and asset.get("fiat_currency") == "EUR"

    #: Saldi per venue: i contenitori si compongono anno per anno.
    by_venue: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    #: Le venue che hanno mosso cripto, per mostrarle sotto il loro contenitore.
    moved: set[str] = set()
    #: Pagamenti dell'intermediario (bollo trattenuto) per anno e contenitore.
    paid: dict[int, dict[str, list[dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    ordered = sorted(operations, key=lambda op: str(op["at"]))
    index = 0
    results: dict[int, dict[str, Any]] = {}
    #: Le venue di ogni contenitore l'anno prima: se cambiano, si riparte.
    members_before: dict[str, frozenset[str]] = {}

    def apply(op: dict[str, Any]) -> None:
        for leg in op["legs"]:
            vid = str(leg["venue_id"])
            if vid in venues:
                by_venue[vid][str(leg["asset_id"])] += Decimal(str(leg["quantity"]))
                if crypto(str(leg["asset_id"])):
                    moved.add(vid)

    for year in sorted(years):
        container = {vid: container_of(v, year) for vid, v in venues.items()}
        members: dict[str, list[str]] = defaultdict(list)
        for vid, name in container.items():
            members[name].append(vid)
        withheld = {
            container[vid] for vid, v in venues.items() if v.get("stamp_duty_paid")
        }

        def balance(
            name: str, members: dict[str, list[str]] = members
        ) -> dict[str, Decimal]:
            total: dict[str, Decimal] = defaultdict(Decimal)
            for vid in members.get(name, ()):
                for asset_id, quantity in by_venue[vid].items():
                    total[asset_id] += quantity
            return total

        def held(
            name: str, balance: Callable[[str], dict[str, Decimal]] = balance
        ) -> bool:
            return any(q > EMPTY for a, q in balance(name).items() if crypto(a))

        begin, finish = year_start(year), year_start(year + 1)
        while index < len(ordered) and str(ordered[index]["at"]) < begin:
            apply(ordered[index])
            index += 1
        rows: dict[str, Row] = {}

        for name in list(members):
            if held(name):
                rows.setdefault(name, Row(name)).held_from_start = True
        start_snapshot = {
            name: {a: q for a, q in balance(name).items() if crypto(a) and q > EMPTY}
            for name in members
        }
        while index < len(ordered) and str(ordered[index]["at"]) < finish:
            op = ordered[index]
            index += 1
            day = local_day(op["at"])
            touched = {
                container[str(leg["venue_id"])]
                for leg in op["legs"]
                if str(leg["venue_id"]) in container
            }
            before = {
                name: {a: q for a, q in balance(name).items() if crypto(a)}
                for name in touched
            }
            was_held = {name: held(name) for name in touched}
            apply(op)
            for leg in op["legs"]:
                name = container.get(str(leg["venue_id"]))
                if name is None:
                    continue
                quantity = Decimal(str(leg["quantity"]))
                if (
                    crypto(str(leg["asset_id"]))
                    and leg["role"] == "in"
                    and quantity > 0
                ):
                    current = rows.setdefault(name, Row(name))
                    if current.first_day is None:
                        current.first_day = day
                if op["kind"] == "buy" and euro(str(leg["asset_id"])) and quantity < 0:
                    rows.setdefault(name, Row(name)).invested += -quantity
            for name in touched:
                if was_held[name] and not held(name):
                    current = rows.setdefault(name, Row(name))
                    current.emptied_day = day
                    current.holdings = {a: q for a, q in before[name].items() if q > 0}
                elif held(name):
                    rows.setdefault(name, Row(name)).emptied_day = None
                if _stamp_duty_payment(op, euro):
                    paid[year][name].append(op)
        estimate = year == today.year and today < date(year, 12, 31)
        last_day = date(year, 12, 31)
        year_days = (date(year + 1, 1, 1) - date(year, 1, 1)).days
        frozen = declared.get(year)
        frozen_rows = _declared_containers(frozen)
        previous = results.get(year - 1)
        previous_declared = _declared_containers(declared.get(year - 1))
        lines = []
        warnings: list[str] = []
        for name, current in sorted(rows.items()):
            if not current.held_from_start and current.first_day is None:
                continue
            if current.emptied_day is not None:
                final_day = current.emptied_day
                holdings = current.holdings
            else:
                final_day = last_day
                holdings = {
                    a: q for a, q in balance(name).items() if crypto(a) and q > EMPTY
                }
            value = ZERO
            unpriced = []
            for asset_id, quantity in sorted(holdings.items()):
                asset = assets[asset_id]
                price = (
                    price_now(asset)
                    if estimate and current.emptied_day is None
                    else price_on(asset, final_day)
                )
                if price is None:
                    unpriced.append(asset["symbol"])
                    continue
                value += quantity * price
            final = round_euro(value)
            start_day = (
                date(year, 1, 1) if current.held_from_start else current.first_day
            )
            assert start_day is not None
            end_day = current.emptied_day or last_day
            days = (end_day - start_day).days + 1
            tax = (final * RATE * days / year_days).quantize(_CENT, ROUND_HALF_UP)
            # Il valore iniziale: il finale dell'anno prima, dichiarato se c'e'.
            # Se le venue del contenitore sono cambiate quel finale non c'e'.
            regrouped = bool(members_before) and members_before.get(name) != frozenset(
                members[name]
            )
            if regrouped:
                start_value = ZERO
                for asset_id, quantity in start_snapshot.get(name, {}).items():
                    price = price_on(assets[asset_id], date(year - 1, 12, 31))
                    if price is not None:
                        start_value += quantity * price
                previous_final = round_euro(start_value)
                previous_source = "regrouped"
            elif (
                name in previous_declared
                and _declared_final(previous_declared[name]) is not None
            ):
                previous_final = _declared_final(previous_declared[name])
                previous_source = "declared"
            elif previous is not None:
                match = next(
                    (r for r in previous["rows"] if r["container"] == name), None
                )
                previous_final = (
                    Decimal(str(match["final_eur"]))
                    if match and not match["emptied"]
                    else ZERO
                )
                previous_source = "computed"
            else:
                start_value = ZERO
                for asset_id, quantity in start_snapshot.get(name, {}).items():
                    price = price_on(assets[asset_id], date(year - 1, 12, 31))
                    if price is not None:
                        start_value += quantity * price
                previous_final = round_euro(start_value)
                previous_source = "computed"
            assert previous_final is not None
            is_withheld = name in withheld
            if unpriced:
                warnings.append(
                    f"crypto.value_unpriced: {name}: {', '.join(unpriced)} senza prezzo"
                    + (
                        " oggi"
                        if estimate and current.emptied_day is None
                        else f" al {final_day.strftime('%d/%m/%Y')}"
                    )
                    + ", fuori dal valore."
                )
            item = frozen_rows.get(name)
            lines.append(
                {
                    "container": name,
                    "venue_ids": sorted(v for v in members[name] if v in moved),
                    "held_from_start": current.held_from_start,
                    "start_day": start_day.isoformat(),
                    "end_day": end_day.isoformat(),
                    "days": days,
                    "year_days": year_days,
                    "emptied": current.emptied_day is not None,
                    "previous_final_eur": float(previous_final),
                    "previous_source": previous_source,
                    "invested_eur": float(current.invested.quantize(_CENT)),
                    "initial_eur": float(
                        (previous_final + current.invested).quantize(_CENT)
                    ),
                    "final_exact_eur": float(value.quantize(_CENT)),
                    "final_eur": float(final),
                    "unpriced": unpriced,
                    "tax_eur": float(tax),
                    "withheld": is_withheld,
                    "withheld_eur": float(tax) if is_withheld else 0.0,
                    "due_eur": 0.0 if is_withheld else float(tax),
                    "payments": [],
                    "declared": _declared_row(item),
                }
            )
        totals = {
            key: float(sum((Decimal(str(line[key])) for line in lines), ZERO))
            for key in (
                "initial_eur",
                "final_eur",
                "tax_eur",
                "withheld_eur",
                "due_eur",
            )
        }
        declared_totals = None
        if frozen_rows:
            declared_totals = {
                "final_eur": float(
                    sum(
                        (
                            _declared_final(item) or ZERO
                            for item in frozen_rows.values()
                        ),
                        ZERO,
                    )
                ),
                "tax_eur": _sum_declared(frozen_rows, "stamp_duty"),
                "due_eur": _sum_declared(frozen_rows, "stamp_duty", due=True),
            }
        results[year] = {
            "year": year,
            "estimate": estimate,
            "rows": lines,
            "totals": totals,
            "declared_totals": declared_totals,
            "warnings": warnings,
        }
        members_before = {name: frozenset(vids) for name, vids in members.items()}
    # Il bollo di un anno l'intermediario lo preleva nell'anno dopo.
    for year, result in results.items():
        for line in result["rows"]:
            if line["withheld"]:
                line["payments"] = [
                    {
                        "operation_id": str(op["id"]),
                        "at": op["at"],
                        "kind": op["kind"],
                        "eur": _payment_eur(op, euro),
                    }
                    for op in paid.get(year + 1, {}).get(line["container"], [])
                ]
    return results


def _stamp_duty_payment(op: dict[str, Any], euro: Callable[[str], bool]) -> bool:
    """Un prelievo dell'intermediario per il bollo, da mostrare sotto la riga.

    La cripto venduta per pagare (vendita con sottotipo «pagamento», M12) o una
    commissione in euro che il motivo dice di bollo. Solo un'informazione: il «da
    versare» dipende dalla marcatura della venue, non da questi pagamenti.
    """
    if op["kind"] == "sell" and op.get("subtype") == "payment":
        return True
    text = f"{op.get('reason') or ''} {op.get('note') or ''}".lower()
    return (
        op["kind"] == "fee"
        and "bollo" in text
        and any(euro(str(leg["asset_id"])) for leg in op["legs"])
    )


def _payment_eur(op: dict[str, Any], euro: Callable[[str], bool]) -> float | None:
    if op["kind"] == "fee":
        amount = sum(
            (
                -Decimal(str(leg["quantity"]))
                for leg in op["legs"]
                if euro(str(leg["asset_id"]))
            ),
            ZERO,
        )
        return float(amount)
    value = op.get("eur_value")
    return round(float(value), 2) if value is not None else None


def _declared_row(item: dict[str, Any] | None) -> dict[str, Any] | None:
    if not item:
        return None

    def number(key: str) -> float | None:
        value = item.get(key)
        return float(Decimal(str(value))) if value not in (None, "") else None

    final = _declared_final(item)
    return {
        "initial_eur": number("initial_value"),
        "invested_eur": number("invested"),
        "final_eur": float(final) if final is not None else None,
        "tax_eur": number("stamp_duty"),
        "withheld": bool(item.get("stamp_duty_withheld")),
    }


def _sum_declared(
    rows: dict[str, dict[str, Any]], key: str, *, due: bool = False
) -> float | None:
    values = [
        Decimal(str(item[key]))
        for item in rows.values()
        if item.get(key) not in (None, "")
        and not (due and item.get("stamp_duty_withheld"))
    ]
    if not values:
        return None
    return float(sum(values, ZERO).quantize(_CENT, ROUND_HALF_UP))
