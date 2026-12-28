"""Il controllo dei prezzi: due fonti a confronto, e il rapporto con ETH.

Nessuna fonte da sola e' affidabile: la prova del 10/11/2026 ha trovato
CoinGecko sbagliato per mesi su wstETH, CRO e OSMO senza nessun errore. Quindi:

- la serie in uso e quella di controllo si confrontano giorno per giorno; un
  asset le cui serie restano lontane oltre la soglia per piu' giorni di fila
  porta un avviso con le due cifre. Decide l'utente, non l'app;
- un token di liquid staking (wstETH, rETH) vale una quantita' di ETH che
  cresce piano: un salto del rapporto da un giorno all'altro e' un errore
  della fonte.

Calcoli puri sulla cache: niente download, niente stato salvato, tranne la
data fino a cui l'amministratore ha segnato l'asset come controllato.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.db import crypto as crypto_db
from app.db.cache import get_valuation_prices
from app.services.crypto.prices import Series, control, in_use, utc_today

#: Scarto oltre il quale un giorno e' fuori soglia.
THRESHOLD = 0.03
#: Giorni di fila fuori soglia perche' l'asset porti l'avviso.
STREAK_DAYS = 3
#: Salto giornaliero del rapporto con ETH che una fonte sana non fa. Tarato
#: l'11/11/2026 su un anno di serie: in Yahoo wstETH e rETH si muovono al massimo
#: del 3,5% in un giorno (i giorni del crollo di febbraio, rientrando il giorno
#: dopo); l'errore di CoinGecko su wstETH saltava del 18-23%.
RATIO_JUMP = 0.05
#: La finestra del confronto: quella che CoinGecko Demo concede.
WINDOW_DAYS = 365


def _closes(series: Series | None, start: date, end: date) -> dict[str, float]:
    if series is None:
        return {}
    return {
        str(row["date"]): float(row["price"])
        for row in get_valuation_prices(series.provider, series.symbol, start, end)
        if row.get("price")
    }


def _episodes(flags: list[bool]) -> int:
    return sum(
        1 for i, flag in enumerate(flags) if flag and (i == 0 or not flags[i - 1])
    )


def _reference(asset: dict[str, Any]) -> dict[str, Any] | None:
    reference_id = asset.get("reference_coingecko_id")
    if not reference_id:
        return None
    return crypto_db.find_asset(coingecko_id=str(reference_id))


def compare(
    asset: dict[str, Any], *, end: date | None = None, detail: bool = False
) -> dict:
    """Esito del controllo; con `detail` anche le serie giorno per giorno."""
    end = end or utc_today()
    start = end - timedelta(days=WINDOW_DAYS)
    used, checking = in_use(asset), control(asset)
    result: dict[str, Any] = {
        "status": "no_control",
        "threshold": THRESHOLD,
        "streak_days": STREAK_DAYS,
        "gap": None,
        "gap_date": None,
        "streak": 0,
        "streak_since": None,
        "flagged_days": 0,
        "episodes": 0,
        "compared_days": 0,
        "reviewed_through": asset.get("check_reviewed_through"),
        "ratio": None,
    }
    if asset.get("kind") == "fiat":
        result["status"] = "not_applicable"
        return result
    primary = _closes(used, start, end)
    second = _closes(checking, start, end)
    common = sorted(set(primary) & set(second))
    gaps = [second[day] / primary[day] - 1 for day in common]
    flags = [abs(gap) > THRESHOLD for gap in gaps]
    if used is None:
        result["status"] = "no_series"
    elif checking is None:
        result["status"] = "no_control"
    elif not common:
        result["status"] = "no_data"
    else:
        streak = 0
        for flag in reversed(flags):
            if not flag:
                break
            streak += 1
        result.update(
            gap=gaps[-1],
            gap_date=common[-1],
            streak=streak,
            streak_since=common[len(common) - streak] if streak else None,
            flagged_days=sum(flags),
            episodes=_episodes(flags),
            compared_days=len(common),
        )
        reviewed = asset.get("check_reviewed_through")
        if streak >= STREAK_DAYS:
            result["status"] = (
                "reviewed" if reviewed and str(reviewed) >= common[-1] else "diverge"
            )
        else:
            result["status"] = "ok"
    reference = _reference(asset)
    ratio_rows: list[dict[str, Any]] = []
    if reference is not None and reference["id"] != asset["id"]:
        ratio_rows = _ratio(asset, reference, start, end, primary, second)
        # Conta la serie in uso: e' quella che valorizza. I salti della serie
        # di controllo dicono che a sbagliare e' il controllo.
        jumps = [row["date"] for row in ratio_rows if row["jump_in_use"]]
        control_jumps = sum(1 for row in ratio_rows if row["jump_control"])
        last = next((row for row in reversed(ratio_rows) if row["in_use"]), None)
        result["ratio"] = {
            "reference_symbol": reference["symbol"],
            "value": last["in_use"] if last else None,
            "date": last["date"] if last else None,
            "jump_days": len(jumps),
            "last_jump": jumps[-1] if jumps else None,
            "control_jump_days": control_jumps,
            "status": "jumps" if jumps else ("stable" if last else "no_data"),
        }
    if detail:
        days = sorted(set(primary) | set(second))
        ratio_by_day = {row["date"]: row for row in ratio_rows}
        result["points"] = [
            {
                "date": day,
                "in_use": primary.get(day),
                "control": second.get(day),
                "gap": (second[day] / primary[day] - 1)
                if day in primary and day in second
                else None,
                "ratio": ratio_by_day.get(day, {}).get("in_use"),
                "control_ratio": ratio_by_day.get(day, {}).get("control"),
            }
            for day in days
        ]
        result["first_date"] = _first_date(used)
    return result


def _ratio(
    asset: dict[str, Any],
    reference: dict[str, Any],
    start: date,
    end: date,
    primary: dict[str, float],
    second: dict[str, float],
) -> list[dict[str, Any]]:
    """Rapporto con il riferimento, fonte per fonte: ognuna con la sua serie di ETH."""
    reference_primary = _closes(in_use(reference), start, end)
    reference_second = (
        _closes(Series("coingecko", str(reference["coingecko_id"])), start, end)
        if reference.get("coingecko_id")
        else {}
    )
    rows = []
    previous: dict[str, float | None] = {"in_use": None, "control": None}
    for day in sorted(set(primary) | set(second)):
        values = {
            "in_use": primary[day] / reference_primary[day]
            if day in primary and reference_primary.get(day)
            else None,
            "control": second[day] / reference_second[day]
            if day in second and reference_second.get(day)
            else None,
        }
        row: dict[str, Any] = {"date": day, **values}
        for key, value in values.items():
            before = previous[key]
            row[f"jump_{key}"] = bool(
                value is not None and before and abs(value / before - 1) > RATIO_JUMP
            )
            if value is not None:
                previous[key] = value
        rows.append(row)
    return rows


def _first_date(series: Series | None) -> str | None:
    if series is None:
        return None
    from app.db.cache import get_price_coverage

    return get_price_coverage(series.provider, series.symbol).get("min_date")


def mark_reviewed(asset: dict[str, Any]) -> str:
    """Segna come controllato fino all'ultimo giorno confrontato (o a oggi)."""
    outcome = compare(asset)
    through = outcome.get("gap_date") or utc_today().isoformat()
    crypto_db.update_asset(asset["id"], {"check_reviewed_through": through})
    return str(through)
