"""Rilevamento degli spike da errore di download nelle serie di prezzo.

Non corregge niente da solo: propone soltanto dei candidati che l'utente
conferma o scarta. L'obiettivo e' lo spike "che rientra subito" -- un prezzo che
salta e il giorno dopo torna dov'era -- tipico di un dato sporco, non di un
movimento vero di mercato.

La soglia e' robusta: si basa sulla MAD (deviazione assoluta mediana) dei
rendimenti, che a differenza della deviazione standard non viene gonfiata dagli
outlier stessi che stiamo cercando. Meglio pochi falsi positivi: chi decide e'
sempre l'utente.
"""

from __future__ import annotations

from statistics import median
from typing import Any

# Un rendimento e' sospetto se supera K_SIGMA volte la scala robusta *oppure* la
# soglia assoluta: la prima cattura gli strumenti tranquilli (dove anche un +8%
# e' anomalo), la seconda evita di segnalare la normale volatilita' di quelli
# nervosi (dove 6*sigma resterebbe piccolo).
K_SIGMA = 6.0
ABS_FLOOR = 0.15  # 15% in un giorno: soglia minima perche' scatti il sospetto.
# Perche' sia "spike che rientra", il giorno dopo il prezzo deve tornare vicino
# al livello pre-spike: entro il 5%.
REVERT_TOL = 0.05
# 1.4826: fattore che rende la MAD confrontabile con la deviazione standard di
# una gaussiana.
_MAD_TO_SIGMA = 1.4826


def _clean_series(points: list[dict[str, Any]]) -> list[tuple[str, float]]:
    series: list[tuple[str, float]] = []
    for point in points:
        price = point.get("price")
        date_str = point.get("date")
        if date_str is None or not isinstance(price, (int, float)):
            continue
        value = float(price)
        if value <= 0:
            continue
        series.append((str(date_str), value))
    series.sort(key=lambda item: item[0])
    return series


def _robust_sigma(returns: list[float]) -> float:
    if not returns:
        return 0.0
    center = median(returns)
    deviations = [abs(r - center) for r in returns]
    return _MAD_TO_SIGMA * median(deviations)


def detect_spikes(points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Candidati spike in una serie di prezzo.

    'points' e' una lista di dict con almeno 'date' (ISO) e 'price' (close). Il
    risultato e' una lista di dict con: date, price, prev_price, next_price,
    pct_change (variazione del giorno in %) e reason ('spike-rientro' oppure
    'ultimo-punto' quando lo spike e' sull'ultima data e non c'e' un domani per
    confermare il rientro).
    """
    series = _clean_series(points)
    if len(series) < 3:
        return []

    returns = [series[i][1] / series[i - 1][1] - 1 for i in range(1, len(series))]
    sigma = _robust_sigma(returns)
    threshold = max(K_SIGMA * sigma, ABS_FLOOR)

    candidates: list[dict[str, Any]] = []
    last_index = len(series) - 1
    for i in range(1, len(series)):
        date_str, price = series[i]
        prev_price = series[i - 1][1]
        r_in = price / prev_price - 1
        if abs(r_in) <= threshold:
            continue

        if i < last_index:
            next_price = series[i + 1][1]
            r_out = next_price / price - 1
            reverts = (r_in > 0) != (r_out > 0) and abs(
                next_price - prev_price
            ) / prev_price < REVERT_TOL
            if not reverts:
                # Salto grande ma che *non* rientra: piu' probabilmente un
                # movimento vero (o uno split). Non lo si propone.
                continue
            reason = "spike-rientro"
        else:
            # Ultimo punto: nessun giorno dopo che confermi il rientro. Si segnala
            # solo per la magnitudine, etichettato come da verificare.
            next_price = None
            reason = "ultimo-punto"

        candidates.append(
            {
                "date": date_str,
                "price": price,
                "prev_price": prev_price,
                "next_price": next_price,
                "pct_change": round(r_in * 100, 2),
                "reason": reason,
            }
        )

    return candidates
