#!/usr/bin/env python3
"""La prova del nove delle cripto: l'Excel contro l'app.

Legge l'Excel (con il convertitore, per tabelle e simboli) e una sandbox dell'app
(con le API, come l'interfaccia) e confronta cinque cose:

1. **apertura**: costo e quantita' degli strati al 31/12/2022, asset per asset;
2. **strati a fine 2023, 2024, 2025 e oggi**: costo degli strati aperti contro le
   copie di fine anno del foglio UTXO;
3. **proventi** del 2023 e del 2024: quelli dell'Excel contro quelli dell'app venuti
   dall'Excel (gli altri, trovati negli estratti, si elencano a parte);
4. **quantita'**: saldo del registro per asset contro i saldi che la macro
   ``_Aggrega_dati`` ricava dai movimenti dell'Excel;
5. **valori di fine anno**: quantita' del registro ai prezzi dell'Excel contro il
   valore finale dichiarato, senza gli euro (lo scarto viene solo dalle quantita').

Gli strati non devono essere uguali: devono differire **solo per scarti con un
nome**. I nomi stanno nel file di spiegazioni (TOML, privato, accanto all'Excel)::

    [[scarto]]
    fase = "2024"          # apertura, 2023, 2024, 2025, oggi, proventi, quantita, valori
                           # (o un elenco: ["2024", "2025", "oggi"])
    asset = "BTC"          # simbolo dell'app (o un elenco); "*" per il totale della fase
    nome = "Esempio di acquisto senza strato nell'Excel"
    eur = 140.0            # facoltativo: l'importo atteso (tolleranza 1 euro)

Uno scarto per asset sotto un euro su strati e proventi e' «arrotondamento» da
se'. Uno scarto senza nome e' «non spiegato» e l'uscita e' 1: la prova passa con 0.
L'uscita stampa cifre vere: non va copiata in file versionati.

Uso::

    backend/.venv/bin/python tools/checks/crypto_excel_compare.py \\
        /tmp/demo/operazioni.xlsm --url http://127.0.0.1:8047

Credenziali della sandbox: ``SANDBOX_USER`` e ``SANDBOX_PASS`` (predefinite quelle
del seed, ``claude``).
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import sys
import tomllib
import urllib.parse
import urllib.request
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "crypto"))

from excel_to_registry import (  # noqa: E402
    Builder,
    Converter,
    convert,
    dec,
    excel_balances,
    find_tables,
    read_table,
)

ZERO = Decimal(0)
ROME = ZoneInfo("Europe/Rome")
CENT = Decimal("0.01")
EURO = Decimal(1)
#: Due quantita' tornano entro questa frazione (i decimali dell'Excel).
QUANTITY_TOLERANCE = Decimal("1e-9")
YEARS = (2023, 2024, 2025)


# ------------------------------------------------------------------ sandbox


class App:
    """Un client minimo dell'API, con il cookie della sessione."""

    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )

    def call(self, method: str, path: str, body: Any = None, **params: Any) -> Any:
        query = f"?{urllib.parse.urlencode(params)}" if params else ""
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            f"{self.base}/api{path}{query}",
            data=data,
            method=method,
            headers={"Content-Type": "application/json"} if data else {},
        )
        with self.opener.open(request, timeout=300) as response:
            text = response.read().decode()
        return json.loads(text) if text else None

    def login(self, user: str, password: str) -> None:
        self.call("POST", "/auth/login", {"username": user, "password": password})


# ------------------------------------------------------------------ righe e spiegazioni


@dataclass
class Gap:
    phase: str
    asset: str
    app: Decimal | None
    excel: Decimal | None
    unit: str  # "eur" o "q"
    name: str | None = None

    @property
    def delta(self) -> Decimal:
        return (self.app or ZERO) - (self.excel or ZERO)


class Explanations:
    def __init__(self, path: Path | None) -> None:
        self.items: list[dict[str, Any]] = []
        if path and path.exists():
            self.items = tomllib.loads(path.read_text(encoding="utf-8")).get(
                "scarto", []
            )
        self.used: set[int] = set()

    def name(self, gap: Gap) -> str | None:
        # «arrotondamento» e' una classe di scarto per asset; sotto un euro,
        # su strati e proventi, la riconosce lo script. Totali, quantita' e
        # valori restano da spiegare.
        if (
            gap.unit == "eur"
            and gap.asset != "*"
            and gap.phase not in ("valori",)
            and abs(gap.delta) < EURO
        ):
            return "arrotondamento (sotto 1 €)"
        for index, item in enumerate(self.items):
            phases = item.get("fase")
            phases = phases if isinstance(phases, list) else [phases]
            if gap.phase not in [str(phase) for phase in phases]:
                continue
            assets = item.get("asset", "*")
            assets = assets if isinstance(assets, list) else [assets]
            if gap.asset not in [str(asset) for asset in assets]:
                continue
            expected = item.get("eur")
            if expected is not None and abs(gap.delta - dec(expected)) > EURO:
                continue
            self.used.add(index)
            return str(item.get("nome") or "spiegato")
        return None

    def unused(self) -> list[dict[str, Any]]:
        return [item for i, item in enumerate(self.items) if i not in self.used]


# ------------------------------------------------------------------ istanti


def end_of_year(year: int) -> datetime:
    return datetime.combine(
        datetime(year, 12, 31).date(), time(23, 59, 59), tzinfo=ROME
    ).astimezone(UTC)


def utc_text(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------ Excel


def excel_open_lots(workbook, sheet: str, symbol) -> dict[str, tuple[Decimal, Decimal]]:
    """Gli strati aperti di una copia del foglio UTXO, sommati per asset dell'app."""
    name = next(
        (
            table
            for table, header in find_tables(workbook, sheet).items()
            if "Quantità utilizzata" in header and "Valore (eur)" in header
        ),
        None,
    )
    if name is None:
        raise SystemExit(f"nel foglio {sheet} non trovo la copia del foglio UTXO")
    out: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO, ZERO])
    for row in read_table(workbook, sheet, name):
        if row["Quantità utilizzata"] is not None or row["Valuta"] is None:
            continue
        asset = symbol(str(row["Valuta"]).strip())
        out[asset][0] += dec(row["Quantità"])
        out[asset][1] += dec(row["Valore (eur)"])
    return {asset: (q, c) for asset, (q, c) in out.items()}


def excel_income(converter: Converter) -> dict[int, Decimal]:
    """Proventi dell'Excel per anno: il valore di ricezione dei proventi dichiarati."""
    income: dict[int, Decimal] = defaultdict(Decimal)
    for op in converter.operations:
        if (
            op.source == "excel"
            and op.kind == "reward"
            and op.declared
            and op.eur_value
        ):
            income[op.at_local.year] += op.eur_value
    return income


def excel_prices(builder: Builder, to_app) -> dict[str, dict[str, Decimal]]:
    """Il foglio «Prezzi Storici» per asset dell'app: giorno → prezzo in euro."""
    out: dict[str, dict[str, Decimal]] = {}
    for item in builder.prices():
        out[to_app(item["asset"])] = {day: dec(price) for day, price in item["points"]}
    return out


def price_on(points: dict[str, Decimal], day: str) -> Decimal | None:
    """Il prezzo del giorno o, se manca la riga, l'ultimo della settimana prima."""
    earlier = [d for d in points if d <= day and d >= _week_before(day)]
    return points[max(earlier)] if earlier else None


def _week_before(day: str) -> str:
    from datetime import date, timedelta

    return (date.fromisoformat(day) - timedelta(days=7)).isoformat()


# ------------------------------------------------------------------ app


def registry_quantities(export: dict[str, Any], until: datetime) -> dict[str, Decimal]:
    """Saldo del registro per asset (somma su venue e reti) fino a un istante."""
    limit = utc_text(until)
    total: dict[str, Decimal] = defaultdict(Decimal)
    for op in export["operations"]:
        if op["at"] > limit:
            continue
        for leg in op["legs"]:
            total[leg["asset"]] += dec(leg["quantity"])
    return total


def app_lots(
    app: App, ids: dict[str, str], assets: set[str], at: datetime
) -> dict[str, tuple[Decimal, Decimal]]:
    out = {}
    for symbol in sorted(assets):
        if symbol not in ids:
            continue
        cost = app.call(
            "GET", "/crypto/tax/cost", asset_id=ids[symbol], at=utc_text(at)
        )
        out[symbol] = (dec(cost["quantity"]), dec(cost["cost_exact"]))
    return out


# ------------------------------------------------------------------ confronto


def compare_lots(
    phase: str,
    app: dict[str, tuple[Decimal, Decimal]],
    excel: dict[str, tuple[Decimal, Decimal]],
    gaps: list[Gap],
    quantities: bool = False,
) -> tuple[Decimal, Decimal]:
    total_app = total_excel = ZERO
    for asset in sorted(set(app) | set(excel), key=str.lower):
        q_app, c_app = app.get(asset, (ZERO, ZERO))
        q_excel, c_excel = excel.get(asset, (ZERO, ZERO))
        total_app += c_app
        total_excel += c_excel
        if abs(c_app - c_excel) >= CENT:
            gaps.append(Gap(phase, asset, c_app, c_excel, "eur"))
        scale = max(abs(q_app), abs(q_excel), EURO)
        if quantities and abs(q_app - q_excel) > QUANTITY_TOLERANCE * scale:
            gaps.append(Gap(phase, asset, q_app, q_excel, "q"))
    return total_app, total_excel


def money(value: Decimal | None) -> str:
    if value is None:
        return "—"
    return f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def quantity(value: Decimal | None) -> str:
    return "—" if value is None else f"{value.normalize():f}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("excel", type=Path, help="l'Excel delle cripto (.xlsm)")
    parser.add_argument("--url", default="http://127.0.0.1:8047", help="la sandbox")
    parser.add_argument("--correzioni", type=Path, help="file di correzioni (TOML)")
    parser.add_argument(
        "--spiegazioni", type=Path, help="scarti con un nome (TOML), accanto all'Excel"
    )
    args = parser.parse_args(argv)
    folder = args.excel.resolve().parent
    corrections = args.correzioni or folder / "correzioni.toml"
    explanations = Explanations(args.spiegazioni or folder / "scarti.toml")

    print("leggo l'Excel…", file=sys.stderr)
    converter, builder, registry = convert(args.excel, corrections)
    workbook = converter.wb

    app = App(args.url)
    app.login(
        os.environ.get("SANDBOX_USER", "claude"),
        os.environ.get("SANDBOX_PASS", "Sandbox!2026claude"),
    )
    print("leggo la sandbox…", file=sys.stderr)
    export = app.call("GET", "/crypto/export")
    app_assets = app.call("GET", "/crypto/assets")["results"]
    ids = {a["symbol"]: a["id"] for a in app_assets}
    # L'import abbina gli asset del file a quelli gia' in anagrafica per id
    # CoinGecko (UST del file e' USTC nell'app): i simboli si traducono cosi'.
    by_coingecko = {
        a["coingecko_id"]: a["symbol"] for a in app_assets if a["coingecko_id"]
    }
    file_assets = {a["symbol"]: a for a in registry["assets"]}

    def to_app(file_symbol: str) -> str:
        item = file_assets.get(file_symbol) or {}
        return by_coingecko.get(item.get("coingecko_id") or "", file_symbol)

    def symbol(excel_symbol: str) -> str:
        return to_app(builder.asset(excel_symbol))

    tax = app.call("GET", "/crypto/tax")
    if not tax.get("start"):
        raise SystemExit("la sandbox non ha l'inizio del calcolo fiscale")
    start = datetime.fromisoformat(tax["start"].replace("Z", "+00:00"))
    fiat = {a["symbol"] for a in export["assets"] if a.get("kind") == "fiat"}
    gaps: list[Gap] = []
    lines: list[str] = []

    # 1. apertura -------------------------------------------------------------
    opening_excel: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO, ZERO])
    for lot in registry["tax_opening"]["lots"]:
        opening_excel[to_app(lot["asset"])][1] += dec(lot["cost_eur"])
    held = registry_quantities(export, start)
    for asset in opening_excel:
        opening_excel[asset][0] = held.get(asset, ZERO)
    excel_open = {a: (q, c) for a, (q, c) in opening_excel.items()}
    app_open = app_lots(app, ids, set(excel_open), start)
    a, e = compare_lots("apertura", app_open, excel_open, gaps, quantities=True)
    lines.append(
        f"1. apertura al {tax['start_local'] or tax['start']}: costo app {money(a)} · Excel {money(e)}"
    )

    # 2. strati a fine anno e oggi ----------------------------------------------
    checkpoints = [(str(y), str(y), end_of_year(y)) for y in YEARS]
    checkpoints.append(("oggi", "UTXO", datetime.now(UTC)))
    for phase, sheet, at in checkpoints:
        excel_lots = excel_open_lots(workbook, sheet, symbol)
        lots = app_lots(app, ids, set(excel_lots) | set(app_open) | set(ids) - fiat, at)
        lots = {k: v for k, v in lots.items() if v != (ZERO, ZERO)}
        a, e = compare_lots(phase, lots, excel_lots, gaps)
        if abs(a - e) >= CENT:
            gaps.append(Gap(phase, "*", a, e, "eur"))
        lines.append(
            f"2. strati a fine {phase}: costo app {money(a)} · Excel {money(e)} · Δ {money(a - e)}"
        )

    # 3. proventi ---------------------------------------------------------------
    income = excel_income(converter)
    for year in (2023, 2024):
        detail = app.call("GET", f"/crypto/tax/years/{year}")
        from_excel = sum(
            (
                dec(e["income_eur"] or 0)
                for e in detail["income"]
                if e["source"] == "excel"
            ),
            ZERO,
        )
        others = [e for e in detail["income"] if e["source"] != "excel"]
        other_sum = sum((dec(e["income_eur"] or 0) for e in others), ZERO)
        if abs(from_excel - income.get(year, ZERO)) >= CENT:
            gaps.append(
                Gap("proventi", str(year), from_excel, income.get(year, ZERO), "eur")
            )
        lines.append(
            f"3. proventi {year}: dall'Excel nell'app {money(from_excel)} · Excel {money(income.get(year))}"
            f" · in più dagli estratti {money(other_sum)} ({len(others)} accrediti)"
        )

    # 4. quantita' --------------------------------------------------------------
    excel_q: dict[str, Decimal] = defaultdict(Decimal)
    for (_account, asset), q in excel_balances(converter.tables).items():
        excel_q[symbol(asset)] += q
    app_q = registry_quantities(export, datetime.now(UTC))
    for asset in sorted(set(excel_q) | set(app_q), key=str.lower):
        if asset in fiat:
            continue
        left, right = app_q.get(asset, ZERO), excel_q.get(asset, ZERO)
        if abs(left - right) > QUANTITY_TOLERANCE * max(abs(left), abs(right), EURO):
            gaps.append(Gap("quantita", asset, left, right, "q"))
    lines.append(
        "4. quantità: saldo del registro per asset contro i movimenti dell'Excel (_Aggrega_dati)"
    )

    # 5. valori di fine anno ai prezzi dell'Excel --------------------------------
    prices = excel_prices(builder, to_app)
    for item in registry["tax_years"]:
        year = item["year"]
        declared = sum(
            (dec(c.get("final_value") or 0) for c in item.get("containers") or []), ZERO
        )
        held = registry_quantities(export, end_of_year(year))
        day = f"{year}-12-31"
        value = ZERO
        unpriced = []
        for asset, q in held.items():
            # Il riquadro dell'Excel vale per le sole cripto: gli euro sui conti non
            # sono cripto-attivita' e restano fuori, come dal prospetto.
            if not q or asset in fiat:
                continue
            price = price_on(prices.get(asset, {}), day)
            if price is None:
                unpriced.append(asset)
                continue
            value += q * price
        if abs(value - declared) >= EURO:
            gaps.append(Gap("valori", str(year), value, declared, "eur"))
        lines.append(
            f"5. valore a fine {year} ai prezzi dell'Excel: registro {money(value)} · dichiarato {money(declared)}"
            + (
                f" · senza prezzo nell'Excel: {', '.join(sorted(unpriced))}"
                if unpriced
                else ""
            )
        )

    # esito -----------------------------------------------------------------------
    print("\n".join(lines))
    unexplained = 0
    print("\nScarti (app − Excel):")
    for gap in gaps:
        gap.name = explanations.name(gap)
        unexplained += gap.name is None
        fmt = money if gap.unit == "eur" else quantity
        delta = money(gap.delta) if gap.unit == "eur" else quantity(gap.delta)
        unit = " €" if gap.unit == "eur" else ""
        print(
            f"  {gap.phase:9} {gap.asset:22} app {fmt(gap.app)}{unit} · Excel {fmt(gap.excel)}{unit}"
            f" · Δ {delta}{unit} · {gap.name or 'NON SPIEGATO'}"
        )
    for item in explanations.unused():
        print(
            f"  (spiegazione non usata: {item.get('fase')} {item.get('asset')} — {item.get('nome')})"
        )
    print(
        f"\n{len(gaps)} scarti, {unexplained} non spiegati: "
        + (
            "la prova del nove passa."
            if not unexplained
            else "la prova del nove non passa."
        )
    )
    return 1 if unexplained else 0


if __name__ == "__main__":
    sys.exit(main())
