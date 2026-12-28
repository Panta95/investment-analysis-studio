#!/usr/bin/env python3
"""Converte l'Excel delle cripto nel formato di scambio ``crypto-registry/1``.

Strumento fuori dall'app: legge le
tabelle dell'Excel per nome, sui valori salvati e senza eseguire macro, e scrive

- il registro nel formato di scambio, che l'app importera' (JSON);
- un rapporto in Markdown: cosa e' diventato cosa, cosa e' stato saltato, il
  confronto dei saldi con quelli che l'Excel ricava dai movimenti, gli strati di
  apertura e i numeri degli anni chiusi.

Le scelte non stanno nel codice ma nel **file di correzioni** (TOML) accanto
all'Excel: conti → venue e rete, simboli, pool, righe da saltare, riclassificare o
aggiungere, strati di apertura. Il codice conosce solo la forma delle tabelle.

Uso::

    backend/.venv/bin/python tools/crypto/excel_to_registry.py \\
        /tmp/demo/operazioni.xlsm

Correzioni, registro e rapporto stanno per predefinito accanto all'Excel
(``correzioni.toml``, ``registro.json``, ``rapporto.md``). L'uscita e' 1 se il file
di correzioni non copre tutti i conti e gli asset usati.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tomllib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from exchange_histories import (
    BinanceSettings,
    Event,
    HistoryError,
    NexoSettings,
    binance_balances,
    read_binance,
    read_nexo,
)

FORMAT = "crypto-registry/1"
ZERO = Decimal(0)
SIGNIFICANT_DIGITS = 15

#: Ordine delle tabelle a parita' di istante: prima entra cio' che porta quantita'
#: (depositi, prelievi dalle pool, proventi), poi cio' che la usa.
TABLE_ORDER = (
    "Depositi",
    "Prelievi",
    "Pool_prelievo",
    "Stake_rewards",
    "Pool_rew",
    "Bridge",
    "Swap",
    "Pool_deposito",
    "Borrow",
    "Borrow_rep",
    "Trasf",
    "Fees_gen",
    "Stake",
    "Unstake",
    "Arrotondamenti",
)

#: Le tabelle dei movimenti e il foglio che le contiene.
SHEETS = {
    "Depositi": "Depositi_prelievi",
    "Prelievi": "Depositi_prelievi",
    "Swap": "Scambi",
    "Trasf": "Trasferimenti",
    "Bridge": "Trasferimenti",
    "Pool_deposito": "Pool",
    "Pool_rew": "Pool",
    "Pool_prelievo": "Pool",
    "Stake": "Staking",
    "Stake_rewards": "Staking",
    "Unstake": "Staking",
    "Borrow": "Borrow",
    "Borrow_rep": "Borrow",
    "Fees_gen": "Fees generiche",
    "Arrotondamenti": "Fees generiche",
}


class ConversionError(Exception):
    """Il file di correzioni non basta a convertire l'Excel."""


# --------------------------------------------------------------------------- numeri


def dec(value: Any) -> Decimal:
    """Un numero dell'Excel come Decimal, senza inventare cifre.

    Excel tiene 15 cifre significative: un float si legge con quelle, cosi'
    0.0032394499999999996 torna 0.00323945. Le celle vuote valgono zero; il testo
    accetta separatori delle migliaia e spazi (anche non separabili).
    """
    if value is None or value == "":
        return ZERO
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        raise TypeError(f"valore booleano dove serve un numero: {value!r}")
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(format(value, f".{SIGNIFICANT_DIGITS}g"))
    if isinstance(value, str):
        text = value.replace("\xa0", "").replace(" ", "").replace(",", "")
        return Decimal(format(float(text), f".{SIGNIFICANT_DIGITS}g"))
    raise TypeError(f"numero non riconosciuto: {value!r}")


def text(value: Decimal | None) -> str | None:
    """Testo decimale senza esponente e senza zeri in coda."""
    if value is None:
        return None
    if value == 0:
        return "0"
    return format(value.normalize(), "f")


def cents(value: Decimal | None) -> Decimal | None:
    """Un totale in euro arrotondato al centesimo (le righe restano esatte)."""
    return None if value is None else value.quantize(Decimal("0.01"))


# --------------------------------------------------------------------------- lettura


@dataclass
class Row:
    table: str
    number: int  # riga del foglio
    data: dict[str, Any]

    @property
    def id(self) -> str:
        return str(self.data.get("ID") or "").strip()

    @property
    def ref(self) -> str:
        return f"{self.table}#{self.number}/{self.id}"

    def __getitem__(self, key: str) -> Any:
        return self.data.get(key)


def read_table(workbook, sheet: str, name: str) -> list[Row]:
    """Le righe di una tabella con nome, senza righe vuote e senza il totale."""
    worksheet = workbook[sheet]
    table = worksheet.tables[name]
    cells = list(worksheet[table.ref])
    header = [
        str(cell.value).strip() if cell.value is not None else "" for cell in cells[0]
    ]
    rows = []
    for line in cells[1:]:
        values = [cell.value for cell in line]
        if all(value is None for value in values):
            continue
        data = dict(zip(header, values))
        if str(data.get("ID") or "").strip().lower() == "totale":
            continue
        rows.append(Row(name, line[0].row, data))
    return rows


def find_tables(workbook, sheet: str) -> dict[str, list[str]]:
    """Nome → intestazioni delle tabelle di un foglio."""
    worksheet = workbook[sheet]
    out = {}
    for name in worksheet.tables:
        first = next(iter(worksheet[worksheet.tables[name].ref]))
        out[name] = [
            str(cell.value).strip() if cell.value is not None else "" for cell in first
        ]
    return out


def as_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(microsecond=0)
    if isinstance(value, date):
        return datetime.combine(value, time())
    return None


# --------------------------------------------------------------------------- correzioni


@dataclass
class Venue:
    name: str
    kind: str
    custody: str
    tax_container: str | None
    stamp_duty_withheld: bool
    archived: bool
    note: str | None


@dataclass
class Asset:
    symbol: str
    name: str
    kind: str
    coingecko_id: str | None
    manual: bool
    note: str | None = None
    #: E8: da questo giorno uno scambio verso l'asset e' fiscalmente rilevante.
    swap_relevant_from: str | None = None


@dataclass
class Corrections:
    tz: ZoneInfo
    tax_start_local: datetime
    venues: dict[str, Venue]
    accounts: dict[str, tuple[str, str | None]]  # conto → (venue, rete)
    assets: dict[str, dict[str, Any]]  # simbolo Excel → voce del file
    pools: dict[str, str]  # nome della pool → simbolo della quota
    loan_asset: str
    interest_accounts: set[str]
    skip: dict[str, str]  # id o tabella#riga → motivo
    reclassify: dict[str, dict[str, Any]]
    opening_force_open: set[str]
    opening_child_times: dict[str, datetime]
    opening_pools: list[str]
    raw: dict[str, Any] = field(repr=False, default_factory=dict)
    #: Periodi del foglio dei prezzi con le date avanti di un giorno (docs/technical/cripto.md §8.4).
    price_shifts: list[tuple[date, date]] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> Corrections:
        with path.open("rb") as handle:
            raw = tomllib.load(handle)
        conversion = raw.get("conversione", {})
        tz = ZoneInfo(conversion.get("fuso", "Europe/Rome"))
        start = datetime.fromisoformat(
            conversion.get("inizio_fiscale", "2023-01-01T00:00")
        )
        venues = {}
        for name, item in raw.get("venue", {}).items():
            venues[name] = Venue(
                name=name,
                kind=item.get("tipo", "manual"),
                custody=item.get("custodia", "platform"),
                tax_container=item.get("contenitore"),
                stamp_duty_withheld=bool(item.get("bollo_trattenuto", False)),
                archived=bool(item.get("archiviata", False)),
                note=item.get("nota"),
            )
        accounts = {}
        for account, item in raw.get("conti", {}).items():
            if isinstance(item, str):
                accounts[account] = (item, None)
            else:
                accounts[account] = (item["venue"], item.get("rete"))
        opening = raw.get("apertura", {})
        child_times = {
            key: datetime.fromisoformat(value)
            if isinstance(value, str)
            else as_datetime(value)
            for key, value in opening.get("figli", {}).items()
        }
        return cls(
            tz=tz,
            tax_start_local=start,
            venues=venues,
            accounts=accounts,
            assets=raw.get("asset", {}),
            pools=raw.get("pool", {}),
            loan_asset=raw.get("prestito", {}).get("asset", "Posizione prestito"),
            interest_accounts=set(raw.get("proventi", {}).get("conti_interessi", [])),
            skip={item["id"]: item["motivo"] for item in raw.get("salta", [])},
            reclassify={item["id"]: item for item in raw.get("riclassifica", [])},
            opening_force_open=set(opening.get("strati_aperti", [])),
            opening_child_times=child_times,
            opening_pools=list(opening.get("pool", [])),
            raw=raw,
            price_shifts=[
                (date.fromisoformat(str(first)), date.fromisoformat(str(last)))
                for first, last in raw.get("prezzi", {}).get("un_giorno_avanti", [])
            ],
        )

    def lookup(self, table: dict[str, Any], row: Row) -> Any:
        """Una voce cercata per ``tabella#riga`` o, in mancanza, per ID."""
        return table.get(f"{row.table}#{row.number}", table.get(row.id))


# --------------------------------------------------------------------------- registro


@dataclass
class Leg:
    account: str  # conto dell'Excel
    excel_asset: str
    quantity: Decimal
    role: str
    cost_eur: Decimal | None = None


@dataclass
class Operation:
    row: Row
    kind: str
    at_local: datetime
    legs: list[Leg]
    subtype: str | None = None
    eur_value: Decimal | None = None
    relevance: str | None = None
    relevance_note: str | None = None
    declared: bool | None = None
    as_loss: bool | None = None
    adjustment_cost: str | None = None
    reason: str | None = None
    note: str | None = None
    source: str = "excel"
    #: Riferimento all'origine se non e' una riga dell'Excel (estratti).
    source_ref: str | None = None
    #: Come valutare un provento senza controvalore: daily_close | month_average.
    valuation: str | None = None
    #: Le righe degli estratti che confermano o correggono un'operazione dell'Excel.
    confirmed_by: list[str] = field(default_factory=list)
    #: Esclusione dalla tassazione decisa dall'utente: (motivo, effetto).
    exclusion: tuple[str, str] | None = None


@dataclass
class HistoryResult:
    label: str
    account: str
    events: list[Event]
    notes: list[str]
    confirmed: list[str] = field(default_factory=list)
    corrected: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    added: list[Operation] = field(default_factory=list)


class Converter:
    def __init__(self, workbook, corrections: Corrections) -> None:
        self.wb = workbook
        self.c = corrections
        self.tables = {
            name: read_table(workbook, SHEETS[name], name) for name in SHEETS
        }
        self.operations: list[Operation] = []
        self.skipped: list[tuple[str, str]] = []  # (riferimento, motivo)
        self.notes: list[str] = []
        self.errors: list[str] = []
        self.coin_table = {
            str(row["Simbolo"]): row
            for row in read_table(workbook, "API_Info", "Coin")
            if row["Simbolo"]
        }
        self.used_reclassify: set[str] = set()
        self.used_skip: set[str] = set()
        self.histories: list[HistoryResult] = []
        #: Simboli arrivati dagli estratti senza voce in [asset].
        self.auto_assets: set[str] = set()

    # ---------------------------------------------------------------- utilita'

    def leg(self, account, asset, quantity, role, cost=None) -> Leg | None:
        quantity = dec(quantity)
        if quantity == 0 and role == "fee":
            return None
        if not account or not asset:
            raise ConversionError(f"gamba senza conto o asset: {account!r} {asset!r}")
        return Leg(str(account).strip(), str(asset).strip(), quantity, role, cost)

    def fee(
        self, row: Row, amount_key="Fees", currency_key="Valuta fees", account=None
    ) -> list[Leg]:
        leg = self.leg(
            account or row["Conto"], row[currency_key], -dec(row[amount_key]), "fee"
        )
        return [leg] if leg else []

    def skip_reason(self, row: Row) -> str | None:
        for key in (f"{row.table}#{row.number}", row.id):
            if key in self.c.skip:
                self.used_skip.add(key)
                return self.c.skip[key]
        return None

    def add(self, op: Operation) -> None:
        reason = self.skip_reason(op.row)
        if reason:
            self.skipped.append((op.row.ref, reason))
            return
        override = None
        for key in (f"{op.row.table}#{op.row.number}", op.row.id):
            if key in self.c.reclassify:
                override = self.c.reclassify[key]
                self.used_reclassify.add(key)
                break
        if override:
            self.apply_override(op, override)
        op.legs = [leg for leg in op.legs if leg is not None]
        self.operations.append(op)

    def apply_override(self, op: Operation, item: dict[str, Any]) -> None:
        kind = item.get("tipo", op.kind)
        op.kind = kind
        op.subtype = item.get("sottotipo", op.subtype if kind == "reward" else None)
        if "motivo" in item:
            op.reason = item["motivo"]
        if "nota" in item:
            op.note = item["nota"]
        if "ora" in item:
            # L'ora vera, letta sulla catena o nell'estratto: quella dell'Excel resta
            # nella nota.
            corrected = datetime.fromisoformat(str(item["ora"]))
            original = f"ora nell'Excel {op.at_local:%d/%m/%Y %H:%M}"
            op.note = f"{op.note} · {original}" if op.note else original
            op.at_local = corrected
        if kind == "spend":
            op.as_loss = bool(item.get("minusvalenza", False))
            op.legs = [
                Leg(
                    leg.account,
                    leg.excel_asset,
                    leg.quantity,
                    "out" if leg.quantity < 0 else "in",
                )
                for leg in op.legs
            ]
            op.adjustment_cost = None
        elif kind == "reward":
            op.declared = bool(item.get("dichiarato", True))
            op.adjustment_cost = None
            op.legs = [
                Leg(
                    leg.account,
                    leg.excel_asset,
                    leg.quantity,
                    "in" if leg.quantity > 0 else "fee",
                )
                for leg in op.legs
            ]
            if "valore" in item:
                op.eur_value = dec(item["valore"])
            elif not op.declared:
                op.eur_value = ZERO
        if "rilevanza" in item:
            op.relevance = item["rilevanza"]

    def local(self, row: Row) -> datetime:
        moment = as_datetime(row["Data"])
        if moment is None:
            raise ConversionError(
                f"{row.ref}: data mancante o non valida ({row['Data']!r})"
            )
        return moment

    # ---------------------------------------------------------------- tabelle

    def convert(self) -> None:
        for name in TABLE_ORDER:
            handler = getattr(self, f"table_{name.lower()}")
            for row in self.tables[name]:
                if not row.id and row["Data"] is None:
                    continue
                handler(row)
        self.added_from_corrections()
        self.sort()
        for key in set(self.c.skip) - self.used_skip:
            self.errors.append(f"correzioni: la riga da saltare «{key}» non esiste")
        for key in set(self.c.reclassify) - self.used_reclassify:
            self.errors.append(
                f"correzioni: la riga da riclassificare «{key}» non esiste"
            )

    def added_from_corrections(self) -> None:
        """[[aggiungi]]: rettifiche che l'Excel non ha, scritte nel file di correzioni.

        Servono dove una quantita' manca nell'Excel e nessun estratto la porta (per
        esempio il rendimento di una vault mai registrato). Il riferimento e'
        ``Correzioni/ID``, stabile fra una conversione e l'altra.
        """
        seen: set[str] = set()
        for index, item in enumerate(self.c.raw.get("aggiungi", []), start=1):
            key = str(item.get("id") or "").strip()
            label = f"correzioni: [[aggiungi]] n. {index}"
            if not key or key in seen:
                self.errors.append(f"{label}: «id» mancante o ripetuto")
                continue
            seen.add(key)
            missing = [
                name
                for name in ("conto", "asset", "quantita", "ora", "motivo")
                if not item.get(name)
            ]
            if missing:
                self.errors.append(f"{label} ({key}): manca {', '.join(missing)}")
                continue
            quantity = dec(str(item["quantita"]))
            if quantity == 0:
                self.errors.append(f"{label} ({key}): quantità zero")
                continue
            row = Row("Correzioni", index, {"ID": key})
            self.add(
                Operation(
                    row,
                    "adjustment",
                    datetime.fromisoformat(str(item["ora"])),
                    [
                        self.leg(
                            item["conto"],
                            item["asset"],
                            quantity,
                            "in" if quantity > 0 else "out",
                        )
                    ],
                    adjustment_cost="keep" if quantity < 0 else None,
                    reason=str(item["motivo"]),
                    note=item.get("nota"),
                    source_ref=f"Correzioni/{key}",
                )
            )

    def sort(self) -> None:
        order = {name: index for index, name in enumerate(TABLE_ORDER)}
        self.operations.sort(
            key=lambda op: (
                op.at_local,
                order.get(op.row.table, len(order)),
                op.row.number,
            )
        )

    # ---------------------------------------------------------------- estratti

    def histories_from_corrections(self, base: Path) -> None:
        """Legge gli estratti indicati in [storici] e li innesta nel registro."""
        section = self.c.raw.get("storici")
        if not section:
            return
        folder = (base / section.get("cartella", ".")).resolve()
        binance = section.get("binance")
        if binance:
            aliases = {
                coin: (
                    item["simbolo"],
                    datetime.fromisoformat(item["fino_al"])
                    if item.get("fino_al")
                    else None,
                )
                for coin, item in binance.get("alias", {}).items()
            }
            settings = BinanceSettings(
                folder=folder,
                offset_hours=int(binance.get("fuso_ore", 1)),
                aliases=aliases,
                tz=self.c.tz,
            )
            events, notes = read_binance(settings)
            self.merge_history(
                "Binance", binance.get("conto", "Binance"), events, notes
            )
        nexo = section.get("nexo")
        if nexo:
            events, notes = read_nexo(NexoSettings(folder=folder, tz=self.c.tz))
            self.merge_history(
                "Nexo",
                nexo.get("conto", "Nexo"),
                events,
                notes,
                keep_kinds=tuple(nexo.get("tieni_tipi", [])),
            )
        self.sort()

    def apply_exclusions(self) -> None:
        """[[escludi]]: operazioni tassabili che l'utente decide di non dichiarare.

        Il fatto resta nel registro con le sue quantita'; cambia solo il trattamento:
        - un provento non e' reddito e il token resta a costo zero;
        - una cessione non da' plusvalenza ne' minusvalenza e il costo degli strati
          consumati esce con la quantita' (alternativa A del 13/11/2026), cosi'
          l'esclusione toglie solo il risultato di quella cessione.
        """
        wanted = {item["ref"]: item for item in self.c.raw.get("escludi", [])}
        found = set()
        for op in self.operations:
            keys = [op.source_ref, op.row.ref, op.row.id]
            key = next((k for k in keys if k and k in wanted), None)
            if key is None:
                continue
            found.add(key)
            reason = wanted[key].get("motivo")
            if not reason:
                self.errors.append(f"correzioni: esclusione di «{key}» senza motivo")
                continue
            if op.kind == "reward":
                op.declared, op.eur_value, op.valuation = False, ZERO, None
                op.exclusion = (reason, "zero_cost")
            elif op.kind in ("sell", "swap"):
                op.exclusion = (reason, "cost_exits")
            else:
                self.errors.append(
                    f"correzioni: «{key}» è un'operazione {op.kind}, non si esclude"
                )
        for key in set(wanted) - found:
            self.errors.append(
                f"correzioni: l'operazione da escludere «{key}» non esiste"
            )

    def merge_history(
        self,
        label: str,
        account: str,
        events: list[Event],
        notes: list[str],
        keep_kinds: tuple[str, ...] = (),
    ) -> None:
        """L'estratto fa fede per il suo conto.

        - un'operazione dell'Excel che l'estratto conferma, da sola o sommando piu'
          righe vicine, resta com'e' (con i suoi valori);
        - un trasferimento con importi diversi si corregge con quelli dell'estratto,
          anche dal lato dell'altro conto;
        - un'operazione dell'Excel tutta su quel conto che l'estratto non conferma
          esce; una con gambe anche altrove resta e si segnala;
        - le righe dell'estratto senza corrispondenza diventano operazioni nuove.
        ``keep_kinds``: tipi dell'Excel che l'estratto non puo' vedere (gli scambi su
        Nexo Pro) e che restano fuori dal confronto.
        """
        result = HistoryResult(label, account, events, notes)
        self.histories.append(result)
        window = timedelta(hours=6)

        def net(op: Operation) -> dict[str, Decimal]:
            out: dict[str, Decimal] = defaultdict(Decimal)
            for leg in op.legs:
                if leg.account == account:
                    out[leg.excel_asset] += leg.quantity
            return {asset: quantity for asset, quantity in out.items() if quantity != 0}

        def same(a: dict, b: dict) -> bool:
            return set(a) == set(b) and all(
                abs(a[k] - b[k]) <= max(Decimal("1e-8"), abs(b[k]) * Decimal("1e-6"))
                for k in a
            )

        candidates = [
            op for op in self.operations if op.kind not in keep_kinds and net(op)
        ]
        nets = {id(op): net(op) for op in candidates}
        matched: dict[int, list[Event]] = {}
        used: set[int] = set()
        # 1. una riga, uguale
        for event in events:
            event_net = event.net()
            for op in candidates:
                if id(op) in matched or abs(op.at_local - event.at_local) > window:
                    continue
                if same(nets[id(op)], event_net):
                    matched[id(op)] = [event]
                    used.add(id(event))
                    break
        # 2. piu' righe vicine della stessa famiglia che sommate danno l'operazione
        for op in candidates:
            if id(op) in matched:
                continue
            target = nets[id(op)]
            reach = timedelta(days=1) if op.kind == "reward" else window
            nearby = [
                event
                for event in events
                if id(event) not in used
                and abs(event.at_local - op.at_local) <= reach
                and set(event.net()) <= set(target)
            ]
            for start in range(len(nearby)):
                total: dict[str, Decimal] = defaultdict(Decimal)
                family = nearby[start].family
                for stop in range(start, min(start + 15, len(nearby))):
                    if nearby[stop].family != family:
                        break
                    for asset, quantity in nearby[stop].net().items():
                        total[asset] += quantity
                    if same(dict(total), target):
                        matched[id(op)] = nearby[start : stop + 1]
                        used.update(id(event) for event in matched[id(op)])
                        break
                if id(op) in matched:
                    break
        # 3. trasferimenti con importi diversi: stesso asset e verso, entro tre giorni
        corrections: dict[int, Event] = {}
        for op in candidates:
            if id(op) in matched or op.kind != "transfer":
                continue
            target = nets[id(op)]
            if len(target) != 1:
                continue
            [(asset, quantity)] = target.items()
            best = None
            for event in events:
                if id(event) in used or event.family != "transfer":
                    continue
                event_net = event.net()
                if set(event_net) != {asset} or (event_net[asset] > 0) != (
                    quantity > 0
                ):
                    continue
                if abs(event.at_local - op.at_local) > timedelta(days=3):
                    continue
                gap = abs(event_net[asset] - quantity)
                if gap > max(abs(quantity) * Decimal("0.01"), Decimal("1e-8")):
                    continue
                if best is None or gap < best[0]:
                    best = (gap, event)
            if best:
                corrections[id(op)] = best[1]
                used.add(id(best[1]))
        # azioni
        keep: list[Operation] = []
        for op in self.operations:
            if id(op) not in nets:
                keep.append(op)
                continue
            if id(op) in matched:
                events_of = matched[id(op)]
                op.confirmed_by = [event.ref for event in events_of]
                if self.needs_split(op, account, events_of):
                    # stesso netto, ma importo e commissione divisi diversamente:
                    # l'altro conto riceve quanto e' partito davvero
                    result.corrected.append(
                        self.correct_transfer(op, account, events_of[0])
                    )
                else:
                    result.confirmed.append(op.row.ref)
                keep.append(op)
            elif id(op) in corrections:
                result.corrected.append(
                    self.correct_transfer(op, account, corrections[id(op)])
                )
                op.confirmed_by = [corrections[id(op)].ref]
                keep.append(op)
            elif all(leg.account == account for leg in op.legs):
                result.dropped.append(
                    f"{op.row.ref} ({op.kind}"
                    + "".join(
                        f", {leg.excel_asset} {text(leg.quantity)}" for leg in op.legs
                    )
                    + ")"
                )
            else:
                result.unresolved.append(op.row.ref)
                keep.append(op)
        self.operations = keep
        for event in events:
            if id(event) in used:
                continue
            op = self.from_event(event, account)
            result.added.append(op)
            self.operations.append(op)

    @staticmethod
    def needs_split(op: Operation, account: str, events: list[Event]) -> bool:
        if op.kind != "transfer" or len(events) != 1 or events[0].sent is None:
            return False
        asset = next(iter(events[0].net()))
        received = [
            leg.quantity
            for leg in op.legs
            if leg.account != account and leg.role == "in" and leg.excel_asset == asset
        ]
        return any(quantity != events[0].sent for quantity in received)

    def correct_transfer(self, op: Operation, account: str, event: Event) -> str:
        """Porta un trasferimento dell'Excel sugli importi dell'estratto."""
        before = ", ".join(f"{leg.account} {text(leg.quantity)}" for leg in op.legs)
        others = [leg for leg in op.legs if leg.account != account]
        asset = next(iter(event.net()))
        new_legs = [Leg(account, a, q, role) for a, q, role in event.legs]
        if event.subtype == "withdrawal" and event.sent is not None:
            for leg in others:
                if leg.role == "in" and leg.excel_asset == asset:
                    leg.quantity = event.sent
        elif event.subtype == "deposit":
            received = event.net()[asset]
            for leg in others:
                if (
                    leg.role == "out"
                    and leg.excel_asset == asset
                    and -leg.quantity > received
                ):
                    network_fee = -leg.quantity - received
                    leg.quantity = -received
                    fee = next(
                        (
                            item
                            for item in others
                            if item.role == "fee"
                            and item.account == leg.account
                            and item.excel_asset == asset
                        ),
                        None,
                    )
                    if fee:
                        fee.quantity -= network_fee
                    else:
                        others.append(Leg(leg.account, asset, -network_fee, "fee"))
                    break
        op.legs = others + new_legs
        after = ", ".join(f"{leg.account} {text(leg.quantity)}" for leg in op.legs)
        return f"{op.row.ref}: {before} → {after}"

    def from_event(self, event: Event, account: str) -> Operation:
        """Un'operazione nuova da una riga dell'estratto."""
        row = Row(event.source, event.lines[0] if event.lines else 0, {"ID": ""})
        op = Operation(
            row,
            event.kind,
            event.at_local,
            [Leg(account, a, q, role) for a, q, role in event.legs],
            subtype=event.subtype,
            reason=event.reason,
            note=event.note,
            source=event.source,
            source_ref=event.ref,
        )
        for asset, _q, _r in event.legs:
            if asset not in self.c.assets and asset not in self.coin_table:
                self.auto_assets.add(asset)
        if event.kind in ("swap", "sell"):
            op.relevance = "auto"
        if event.kind == "buy":  # costo = euro spesi, commissione in euro compresa
            op.eur_value = -sum(
                (
                    q
                    for a, q, role in event.legs
                    if a == "eur" and role in ("out", "fee")
                ),
                ZERO,
            )
        if event.kind == "sell":
            received = [q for a, q, role in event.legs if a == "eur" and role == "in"]
            if received:
                op.eur_value = sum(received, ZERO)
            else:  # pagamento con cripto: incasso al valore del giorno
                op.valuation = event.valuation or "daily_close"
        if event.kind == "spend":
            op.as_loss = False
        if event.kind == "adjustment":
            negative = any(q < 0 for _a, q, _r in event.legs)
            op.adjustment_cost = "keep" if negative else None
        if event.kind == "reward":
            year = event.at_local.year
            undeclared = set(
                self.c.raw.get("proventi", {}).get("non_dichiarati_anni", [])
            )
            if year in undeclared:
                op.declared, op.eur_value = False, ZERO
                op.note = "; ".join(
                    filter(
                        None, [op.note, f"{year}: non dichiarato, costo di carico zero"]
                    )
                )
            elif event.at_local < self.c.tax_start_local:
                op.declared, op.eur_value = True, ZERO
                op.note = "; ".join(
                    filter(None, [op.note, "prima dell'inizio fiscale: costo zero"])
                )
            else:
                op.declared, op.valuation = True, event.valuation or "daily_close"
        return op

    def table_depositi(self, row: Row) -> None:
        legs = [
            self.leg(row["Conto"], row["Valuta"], row["Quantità"], "in"),
            *self.fee(row),
        ]
        self.add(Operation(row, "transfer", self.local(row), legs, subtype="deposit"))

    def table_prelievi(self, row: Row) -> None:
        legs = [
            self.leg(row["Conto"], row["Valuta"], -dec(row["Quantità"]), "out"),
            *self.fee(row),
        ]
        self.add(
            Operation(row, "transfer", self.local(row), legs, subtype="withdrawal")
        )

    def table_swap(self, row: Row) -> None:
        sold, bought = str(row["Valuta_v"]).strip(), str(row["Valuta_a"]).strip()
        legs = [
            self.leg(row["Conto"], sold, -dec(row["Q.1 (venduta)"]), "out"),
            self.leg(row["Conto"], bought, row["Q.2 (acquistata)"], "in"),
            *self.fee(row),
        ]
        flag = row["Flag"]
        if sold == "eur":
            kind = "buy"
            value = dec(row["Q.1 (venduta)"])
            if str(row["Valuta fees"]).strip() == "eur":
                value += dec(row["Fees"])
            op = Operation(row, kind, self.local(row), legs, eur_value=value)
            if flag not in (None, "Acquisto"):
                self.notes.append(
                    f"{row.ref}: acquisto in euro marcato «{flag}» nell'Excel"
                )
        elif bought == "eur":
            op = Operation(
                row,
                "sell",
                self.local(row),
                legs,
                eur_value=dec(row["Q.2 (acquistata)"]),
                relevance="auto",
            )
        else:
            value = dec(row["QxPv"]) if isinstance(row["QxPv"], int | float) else ZERO
            op = Operation(
                row,
                "swap",
                self.local(row),
                legs,
                eur_value=value if value > 0 else None,
                relevance="no",
                relevance_note="criterio dell'Excel: scambio non rilevante",
            )
            if flag not in (None, "Scambio"):
                self.notes.append(
                    f"{row.ref}: scambio fra cripto marcato «{flag}» nell'Excel"
                )
        self.add(op)

    def table_trasf(self, row: Row) -> None:
        legs = [
            self.leg(row["Da"], row["Valuta"], -dec(row["Quantità"]), "out"),
            self.leg(row["A"], row["Valuta"], row["Quantità"], "in"),
            *self.fee(row, account=row["Da"]),
        ]
        self.add(Operation(row, "transfer", self.local(row), legs))

    def table_bridge(self, row: Row) -> None:
        legs = [
            self.leg(row["Conto_1"], row["Valuta_1"], -dec(row["Quantità_1"]), "out"),
            self.leg(row["Conto_2"], row["Valuta_2"], row["Quantità_2"], "in"),
            *self.fee(row, "Fees_1", "Valuta_fees_1", row["Conto_1"]),
            *self.fee(row, "Fees_2", "Valuta_fees_2", row["Conto_2"]),
        ]
        if str(row["Valuta_1"]).strip() == str(row["Valuta_2"]).strip():
            op = Operation(row, "transfer", self.local(row), legs, note="bridge")
        else:
            op = Operation(
                row,
                "swap",
                self.local(row),
                legs,
                relevance="no",
                relevance_note="criterio dell'Excel: bridge che cambia asset, non rilevante",
                note="bridge",
            )
        self.add(op)

    def pool_asset(self, row: Row) -> str:
        name = str(row["Pool"]).strip()
        if name not in self.c.pools:
            raise ConversionError(
                f"{row.ref}: pool «{name}» assente da [pool] nelle correzioni"
            )
        return self.c.pools[name]

    def table_pool_deposito(self, row: Row) -> None:
        lp = self.pool_asset(row)
        legs = [
            self.leg(row["Conto"], row["Valuta 1"], -dec(row["Quantità 1"]), "out"),
            self.leg(row["Conto"], row["Valuta 2"], -dec(row["Quantità 2"]), "out"),
            self.leg(row["Conto"], lp, row["Token LP"], "in"),
            *self.fee(row),
        ]
        self.add(
            Operation(
                row,
                "swap",
                self.local(row),
                legs,
                subtype="pool_deposit",
                relevance="no",
                relevance_note="criterio dell'Excel: deposito in pool non rilevante",
                note=f"pool {row['Pool']}",
            )
        )

    def table_pool_prelievo(self, row: Row) -> None:
        lp = self.pool_asset(row)
        legs = [
            self.leg(row["Conto"], lp, -dec(row["Token LP"]), "out"),
            self.leg(
                row["Conto"],
                row["Valuta 1"],
                row["Quantità 1"],
                "in",
                dec(row["Valore 1"]),
            ),
            self.leg(
                row["Conto"],
                row["Valuta 2"],
                row["Quantità 2"],
                "in",
                dec(row["Valore 2"]),
            ),
            *self.fee(row),
        ]
        self.add(
            Operation(
                row,
                "swap",
                self.local(row),
                legs,
                subtype="pool_withdrawal",
                relevance="no",
                relevance_note="criterio dell'Excel: prelievo dalla pool non rilevante; "
                "costo di ciascun lato da «Valore 1» e «Valore 2»",
                note=f"pool {row['Pool']}",
            )
        )

    def reward(self, row: Row, subtype: str) -> None:
        legs = [
            self.leg(row["Conto"], row["Valuta"], row["Quantità"], "in"),
            *self.fee(row),
        ]
        moment = self.local(row)
        value = dec(row["PlusValenza / Valore iniziale"])
        note = row["Note"] if "Note" in row.data else None
        if moment < self.c.tax_start_local:
            note = "; ".join(
                filter(None, [note, "prima dell'inizio fiscale: costo zero nell'Excel"])
            )
        self.add(
            Operation(
                row,
                "reward",
                moment,
                legs,
                subtype=subtype,
                eur_value=value,
                declared=True,
                note=note or None,
            )
        )

    def table_stake_rewards(self, row: Row) -> None:
        note = str(row["Note"] or "").lower()
        if row.id.lower().startswith("air"):
            subtype = "airdrop"
        elif "cashback" in note:
            subtype = "cashback"
        elif str(row["Conto"]).strip() in self.c.interest_accounts:
            subtype = "interest"
        else:
            subtype = "staking"
        self.reward(row, subtype)

    def table_pool_rew(self, row: Row) -> None:
        self.reward(row, "pool")

    def table_borrow(self, row: Row) -> None:
        collateral = dec(row["Collaterale"])
        legs = [
            self.leg(row["Conto"], row["Valuta_1"], -collateral, "out"),
            self.leg(row["Conto"], self.c.loan_asset, collateral, "in"),
            self.leg(row["Conto"], row["Valuta_2"], row["Prestito"], "in"),
            *self.fee(row),
        ]
        self.add(
            Operation(
                row,
                "swap",
                self.local(row),
                legs,
                subtype="loan_open",
                relevance="no",
                relevance_note="apertura di un prestito: il collaterale passa nella posizione",
                note="prestito (solo storia); i saldi dell'Excel non contavano questa tabella",
            )
        )

    def table_borrow_rep(self, row: Row) -> None:
        returned = dec(row["Collaterale"]) + (
            dec(row["Fees"])
            if str(row["Valuta fees"]).strip() == str(row["Valuta_1"]).strip()
            else ZERO
        )
        legs = [
            self.leg(row["Conto"], row["Valuta_2"], -dec(row["Prestito"]), "out"),
            self.leg(row["Conto"], self.c.loan_asset, -returned, "out"),
            self.leg(row["Conto"], row["Valuta_1"], returned, "in"),
            *self.fee(row),
        ]
        self.add(
            Operation(
                row,
                "swap",
                self.local(row),
                legs,
                subtype="loan_close",
                relevance="no",
                relevance_note="chiusura di un prestito: il collaterale torna, meno la commissione",
                note="prestito (solo storia); i saldi dell'Excel non contavano questa tabella",
            )
        )

    def table_fees_gen(self, row: Row) -> None:
        legs = self.fee(row)
        if not legs:
            self.skipped.append((row.ref, "commissione zero"))
            return
        self.add(Operation(row, "fee", self.local(row), legs, reason=row["Motivo"]))

    def stake_fee(self, row: Row, what: str) -> None:
        legs = self.fee(row)
        if not legs:
            self.skipped.append(
                (row.ref, f"{what} senza commissione: nessun fatto nel registro")
            )
            return
        note = f"{what} di {text(dec(row['Quantità']))} {row['Valuta']}: conta solo la commissione"
        self.add(Operation(row, "fee", self.local(row), legs, reason=what, note=note))

    def table_stake(self, row: Row) -> None:
        self.stake_fee(row, "staking nativo")

    def table_unstake(self, row: Row) -> None:
        self.stake_fee(row, "fine dello staking nativo")

    def table_arrotondamenti(self, row: Row) -> None:
        if row["Attivo"] is not True:
            self.skipped.append((row.ref, "rettifica non attiva nell'Excel"))
            return
        quantity = dec(row["Quantità"])
        role = "in" if quantity > 0 else "out"
        legs = [self.leg(row["Conto"], row["Valuta"], quantity, role)]
        self.add(
            Operation(
                row,
                "adjustment",
                self.local(row),
                legs,
                adjustment_cost="keep" if quantity < 0 else None,
                reason=row["Motivo"] or "rettifica dell'Excel",
            )
        )


# --------------------------------------------------------------------------- saldi


def excel_balances(tables: dict[str, list[Row]], until: datetime | None = None) -> dict:
    """I saldi per (conto, valuta) come li calcola la macro ``_Aggrega_dati``.

    Riscritta qui in modo indipendente dal registro, per controllarlo: prestito e
    quantita' dello staking nativo non contano, le rettifiche solo se attive.
    """
    balance: dict[tuple[str, str], Decimal] = defaultdict(Decimal)

    def add(account, asset, quantity):
        if account is None or asset is None:
            return
        balance[(str(account).strip(), str(asset).strip())] += dec(quantity)

    def rows(name):
        for row in tables[name]:
            moment = as_datetime(row["Data"])
            if moment is None or (until is not None and moment > until):
                continue
            yield row

    for row in rows("Depositi"):
        add(row["Conto"], row["Valuta"], dec(row["Quantità"]) - dec(row["Fees"]))
    for row in rows("Prelievi"):
        add(row["Conto"], row["Valuta"], -dec(row["Quantità"]) - dec(row["Fees"]))
    for row in rows("Swap"):
        add(row["Conto"], row["Valuta_v"], -dec(row["Q.1 (venduta)"]))
        add(row["Conto"], row["Valuta_a"], row["Q.2 (acquistata)"])
        add(row["Conto"], row["Valuta fees"], -dec(row["Fees"]))
    for row in rows("Trasf"):
        add(row["Da"], row["Valuta"], -dec(row["Quantità"]))
        add(row["A"], row["Valuta"], row["Quantità"])
        add(row["Da"], row["Valuta fees"], -dec(row["Fees"]))
    for row in rows("Bridge"):
        add(row["Conto_1"], row["Valuta_1"], -dec(row["Quantità_1"]))
        add(row["Conto_1"], row["Valuta_fees_1"], -dec(row["Fees_1"]))
        add(row["Conto_2"], row["Valuta_2"], row["Quantità_2"])
        add(row["Conto_2"], row["Valuta_fees_2"], -dec(row["Fees_2"]))
    for row in rows("Pool_deposito"):
        add(row["Conto"], row["Valuta 1"], -dec(row["Quantità 1"]))
        add(row["Conto"], row["Valuta 2"], -dec(row["Quantità 2"]))
        add(row["Conto"], row["Valuta fees"], -dec(row["Fees"]))
    for row in rows("Pool_rew"):
        add(row["Conto"], row["Valuta"], row["Quantità"])
        add(row["Conto"], row["Valuta fees"], -dec(row["Fees"]))
    for row in rows("Pool_prelievo"):
        add(row["Conto"], row["Valuta 1"], row["Quantità 1"])
        add(row["Conto"], row["Valuta 2"], row["Quantità 2"])
        add(row["Conto"], row["Valuta fees"], -dec(row["Fees"]))
    for row in rows("Fees_gen"):
        add(row["Conto"], row["Valuta fees"], -dec(row["Fees"]))
    for row in rows("Arrotondamenti"):
        if row["Attivo"] is True:
            add(row["Conto"], row["Valuta"], row["Quantità"])
    for name in ("Stake", "Unstake"):
        for row in rows(name):
            add(row["Conto"], row["Valuta fees"], -dec(row["Fees"]))
    for row in rows("Stake_rewards"):
        add(row["Conto"], row["Valuta"], row["Quantità"])
        add(row["Conto"], row["Valuta fees"], -dec(row["Fees"]))
    return balance


def registry_balances(
    operations: list[Operation], until: datetime | None = None, before=False
) -> dict:
    """Saldi per (conto, asset dell'Excel) ricavati dalle gambe del registro."""
    balance: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for op in operations:
        if until is not None and (
            op.at_local >= until if before else op.at_local > until
        ):
            continue
        for leg in op.legs:
            balance[(leg.account, leg.excel_asset)] += leg.quantity
    return balance


def differences(left: dict, right: dict, tolerance=Decimal("1e-12")) -> list[tuple]:
    keys = sorted(set(left) | set(right))
    out = []
    for key in keys:
        a, b = left.get(key, ZERO), right.get(key, ZERO)
        if abs(a - b) > tolerance:
            out.append((key, a, b, a - b))
    return out


# --------------------------------------------------------------------------- uscita


class Builder:
    def __init__(self, converter: Converter, source: Path) -> None:
        self.cv = converter
        self.c = converter.c
        self.source = source
        self.report: list[str] = []
        self.asset_defs: dict[str, Asset] = {}
        self.missing_accounts: set[str] = set()
        self.missing_assets: set[str] = set()

    # ---------------------------------------------------------------- mappature

    def utc(self, moment: datetime) -> str:
        aware = moment.replace(tzinfo=self.c.tz)
        return aware.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    def venue(self, account: str) -> tuple[str, str | None]:
        if account not in self.c.accounts:
            self.missing_accounts.add(account)
            return account, None
        name, network = self.c.accounts[account]
        if name not in self.c.venues:
            self.cv.errors.append(
                f"correzioni: il conto «{account}» punta alla venue «{name}», non definita"
            )
        return name, network

    def asset(self, excel_symbol: str) -> str:
        if excel_symbol in self.asset_defs:
            return self.asset_defs[excel_symbol].symbol
        item = self.c.assets.get(excel_symbol)
        coin = self.cv.coin_table.get(excel_symbol)
        if item is None and excel_symbol in self.cv.auto_assets:
            item = {
                "tipo": "token",
                "manuale": True,
                "nota": "Dagli estratti dell'exchange: id CoinGecko da completare "
                "se serve un prezzo",
            }
        if (
            item is None
            and excel_symbol not in self.c.pools.values()
            and excel_symbol != self.c.loan_asset
        ):
            self.missing_assets.add(excel_symbol)
            item = {}
        item = item or {}
        manual = bool(item.get("manuale", False))
        coingecko = (
            None
            if manual
            else item.get("coingecko", coin["Simbolo coingecko"] if coin else None)
        )
        if excel_symbol in self.c.pools.values() or excel_symbol == self.c.loan_asset:
            manual, coingecko = True, None
        if not manual and not coingecko and item.get("tipo") != "fiat":
            manual = True
        name = item.get("nome") or (
            str(coin["Coin"]) if coin and coin["Coin"] else excel_symbol
        )
        kind = item.get("tipo") or ("token" if manual else "coin")
        definition = Asset(
            symbol=item.get("simbolo", excel_symbol),
            name=name,
            kind=kind,
            coingecko_id=coingecko,
            manual=manual,
            note=item.get("nota"),
            swap_relevant_from=(
                str(item["scambio_rilevante_dal"])
                if item.get("scambio_rilevante_dal")
                else "1970-01-01"
                if item.get("scambio_rilevante") is True
                else None
            ),
        )
        self.asset_defs[excel_symbol] = definition
        return definition.symbol

    # ---------------------------------------------------------------- prezzi

    def prices(self) -> list[dict[str, Any]]:
        """Il foglio «Prezzi Storici»: prezzi giornalieri in euro (docs/technical/cripto.md §8.4).

        La macro data il prezzo alla chiusura del giorno (toglie un giorno al
        punto di CoinGecko delle 00:00), come Yahoo; nei periodi di
        ``[prezzi] un_giorno_avanti`` le date sono avanti di un giorno e si
        riportano indietro. Se due righe finiscono sullo stesso giorno vale
        quella spostata. L'ultima riga, quando ripete la penultima, e' la copia
        che la macro aggiunge in fondo e toglie all'aggiornamento: si salta.
        Entrano solo le colonne degli asset del registro; l'app decide dove
        usarli.
        """
        self.price_notes: list[str] = []
        try:
            worksheet = self.cv.wb["Prezzi Storici"]
            table = worksheet.tables["Prezzi_storici"]
        except KeyError:
            self.price_notes.append("Il foglio «Prezzi Storici» non c'è.")
            return []
        cells = list(worksheet[table.ref])
        header = [str(c.value).strip() if c.value is not None else "" for c in cells[0]]
        lines = [[c.value for c in line] for line in cells[1:]]
        lines = [line for line in lines if as_datetime(line[0])]
        if len(lines) > 1 and lines[-1][1:] == lines[-2][1:]:
            lines = lines[:-1]
            self.price_notes.append(
                "Saltata l'ultima riga del foglio: ripete la penultima."
            )
        shifted_rows = 0
        series: dict[str, dict[str, tuple[bool, float]]] = defaultdict(dict)
        unused: list[str] = []
        for index, column in enumerate(header):
            if index == 0 or not column:
                continue
            if column not in self.asset_defs:
                unused.append(column)
                continue
            key = self.asset_defs[column].symbol
            for line in lines:
                value = line[index]
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    continue
                if value <= 0:
                    continue
                day = as_datetime(line[0]).date()
                shifted = any(
                    first <= day <= last for first, last in self.c.price_shifts
                )
                if shifted:
                    day -= timedelta(days=1)
                    shifted_rows += 1
                current = series[key].get(day.isoformat())
                if current is None or (shifted and not current[0]):
                    series[key][day.isoformat()] = (shifted, float(f"{value:.15g}"))
        if unused:
            self.price_notes.append(
                "Colonne senza operazioni nel registro, non portate: "
                + ", ".join(sorted(unused, key=str.lower))
                + "."
            )
        if self.c.price_shifts:
            spans = ", ".join(
                f"{first.isoformat()} – {last.isoformat()}"
                for first, last in self.c.price_shifts
            )
            self.price_notes.append(
                f"Date riportate indietro di un giorno ({spans}): {shifted_rows} prezzi."
            )
        return [
            {
                "asset": key,
                "currency": "EUR",
                "source": "excel",
                "points": [[day, points[day][1]] for day in sorted(points)],
            }
            for key, points in sorted(series.items(), key=lambda item: item[0].lower())
            if points
        ]

    # ---------------------------------------------------------------- pezzi

    def operation(self, op: Operation) -> dict[str, Any]:
        legs = []
        for leg in op.legs:
            venue, network = self.venue(leg.account)
            item = {
                "venue": venue,
                "network": network,
                "asset": self.asset(leg.excel_asset),
                "quantity": text(leg.quantity),
                "role": leg.role,
            }
            if leg.cost_eur is not None:
                item["cost_eur"] = text(leg.cost_eur)
            legs.append(item)
        out: dict[str, Any] = {
            "kind": op.kind,
            "subtype": op.subtype,
            "at": self.utc(op.at_local),
            "legs": legs,
            "eur_value": text(op.eur_value),
        }
        if op.relevance is not None:
            out["relevance"] = op.relevance
            out["relevance_note"] = op.relevance_note
        if op.kind == "reward":
            out["declared"] = bool(op.declared)
        if op.kind == "spend":
            out["as_loss"] = bool(op.as_loss)
        if op.adjustment_cost:
            out["adjustment_cost"] = op.adjustment_cost
        if op.valuation:
            out["valuation"] = op.valuation
        if op.exclusion:
            out["tax_exclusion"] = {
                "reason": op.exclusion[0],
                "effect": op.exclusion[1],
            }
        out["reason"] = op.reason
        out["note"] = op.note
        out["source"] = op.source
        out["source_ref"] = op.source_ref or op.row.ref
        if op.confirmed_by:
            out["confirmed_by"] = op.confirmed_by
        out["source_local_time"] = op.at_local.isoformat()
        return out

    def opening(self) -> tuple[dict[str, Any], list[list[str]], list[str]]:
        """Strati di apertura: costo dall'Excel, quantita' dal registro."""
        start = self.c.tax_start_local
        lots = read_table(self.cv.wb, "UTXO", "UTXO_Tab")
        times: dict[str, datetime] = dict(self.c.opening_child_times)
        for op in self.cv.operations:
            if op.source == "excel":
                times.setdefault(op.row.id, op.at_local)
        for rows in self.cv.tables.values():  # anche righe saltate o superate
            for row in rows:
                moment = as_datetime(row["Data"])
                if row.id and moment:
                    times.setdefault(row.id, moment)
        problems = []
        chosen: list[Row] = []
        for lot in lots:
            born = as_datetime(lot["Data"])
            if born is None or born >= start:
                continue
            if (
                lot.id in self.c.opening_force_open
                or lot["Quantità utilizzata"] is None
            ):
                chosen.append(lot)
                continue
            child = str(lot["ID figlio"] or "").strip()
            if not child:
                problems.append(
                    f"{lot.ref}: consumato senza «ID figlio»; considerato chiuso"
                )
                continue
            if child not in times:
                problems.append(
                    f"{lot.ref}: figlio «{child}» sconosciuto; considerato chiuso"
                )
                continue
            if times[child] >= start:
                chosen.append(lot)
        balances_by_asset: dict[str, Decimal] = defaultdict(Decimal)
        for (_account, asset), quantity in registry_balances(
            self.cv.operations, start, before=True
        ).items():
            balances_by_asset[asset] += quantity
        per_asset = Counter(str(lot["Valuta"]).strip() for lot in chosen)
        out_lots = []
        table = []
        for lot in sorted(chosen, key=lambda r: (str(r["Valuta"]).lower(), r.number)):
            asset = str(lot["Valuta"]).strip()
            excel_quantity = dec(lot["Quantità"])
            if per_asset[asset] == 1:
                quantity = balances_by_asset.get(asset, ZERO)
            else:
                quantity = excel_quantity
                problems.append(
                    f"{lot.ref}: {per_asset[asset]} strati per {asset}, quantità dell'Excel"
                )
            if quantity <= 0:
                problems.append(
                    f"{lot.ref}: saldo del registro {text(quantity)} per {asset}"
                )
            cost = dec(lot["Valore (eur)"])
            born = as_datetime(lot["Data"])
            out_lots.append(
                {
                    "asset": self.asset(asset),
                    "quantity": text(quantity),
                    "cost_eur": text(cost),
                    "acquired_at": self.utc(born),
                    "source_ref": lot.ref,
                    "note": f"quantità nell'Excel {text(excel_quantity)}"
                    if quantity != excel_quantity
                    else None,
                }
            )
            table.append(
                [
                    asset,
                    lot.id,
                    born.date().isoformat(),
                    text(excel_quantity),
                    text(quantity),
                    text(cost),
                ]
            )
        deposits = {row.id: row for row in self.cv.tables["Pool_deposito"]}
        lp_assets = set()
        for pool_id in self.c.opening_pools:
            row = deposits.get(pool_id)
            if row is None:
                problems.append(f"apertura: deposito in pool «{pool_id}» inesistente")
                continue
            lp = self.c.pools[str(row["Pool"]).strip()]
            lp_assets.add(lp)
            quantity = balances_by_asset.get(lp, ZERO)
            cost = dec(row["Valore 1"]) + dec(row["Valore 2"])
            born = as_datetime(row["Data"])
            out_lots.append(
                {
                    "asset": self.asset(lp),
                    "quantity": text(quantity),
                    "cost_eur": text(cost),
                    "acquired_at": self.utc(born),
                    "source_ref": row.ref,
                    "note": "quota di pool: costo = Valore 1 + Valore 2 del deposito",
                }
            )
            table.append(
                [
                    lp,
                    pool_id,
                    born.date().isoformat(),
                    text(dec(row["Token LP"])),
                    text(quantity),
                    text(cost),
                ]
            )
        covered = {str(lot["Valuta"]).strip() for lot in chosen} | lp_assets
        for asset, quantity in sorted(balances_by_asset.items()):
            if asset not in covered and quantity != 0 and asset != "eur":
                problems.append(
                    f"saldo senza strato all'apertura: {asset} {text(quantity)}"
                )
        opening = {
            "start": self.utc(start),
            "start_local": start.isoformat(),
            "lots": out_lots,
        }
        return opening, table, problems

    def tax_years(self) -> tuple[list[dict[str, Any]], list[str]]:
        names = {
            "Valore finale anno precedente": "previous_final_value",
            "Investito": "invested",
            "Valore iniziale": "initial_value",
            "Valore finale": "final_value",
            "Valore finale arrotondato": "final_value_rounded",
            "Imposta bollo": "stamp_duty",
            "Imposta bollo effettiva": "stamp_duty_effective",
        }
        notes = []
        boxes: dict[int, list[dict[str, Any]]] = {}
        per_lot: dict[int, Decimal] = {}
        years = sorted(
            int(ws.title)
            for ws in self.cv.wb.worksheets
            if re.fullmatch(r"20\d\d", ws.title)
        )
        for year in years:
            for name, header in find_tables(self.cv.wb, str(year)).items():
                if "Container" in header and "Valore finale" in header:
                    rows = []
                    for row in read_table(self.cv.wb, str(year), name):
                        container = str(row["Container"] or "").strip()
                        if not container or container.lower() == "totale":
                            continue
                        item: dict[str, Any] = {"container": container}
                        for column, key in names.items():
                            if column in row.data and row[column] is not None:
                                item[key] = text(dec(row[column]))
                        item["stamp_duty_withheld"] = (
                            str(row["Pagata in precedenza"] or "").upper() == "SI"
                        )
                        rows.append(item)
                    boxes[year] = rows
                elif "Bollo 0,2%" in header:
                    per_lot[year] = sum(
                        (
                            dec(row["Bollo 0,2%"])
                            for row in read_table(self.cv.wb, str(year), name)
                        ),
                        ZERO,
                    )
        income: dict[int, Decimal] = defaultdict(Decimal)
        for op in self.cv.operations:
            if op.kind == "reward" and op.declared and op.eur_value:
                income[op.at_local.year] += op.eur_value
        out = []
        for year in years:
            containers = boxes.get(year)
            note = None
            if containers is None and year + 1 in boxes:
                containers = [
                    {
                        "container": item["container"],
                        "final_value": item.get("previous_final_value"),
                    }
                    for item in boxes[year + 1]
                ]
                note = (
                    f"nessun riquadro per contenitore nel foglio {year}: valori finali dal "
                    f"riquadro {year + 1} («Valore finale anno precedente»)"
                )
                notes.append(note)
            out.append(
                {
                    "year": year,
                    "status": "closed",
                    "origin": "excel",
                    "income_eur": text(cents(income.get(year, ZERO))),
                    "containers": containers or [],
                    "stamp_duty_per_lot_eur": text(cents(per_lot.get(year))),
                    "note": note,
                }
            )
        return out, notes

    # ---------------------------------------------------------------- tutto

    def build(self) -> dict[str, Any]:
        operations = [self.operation(op) for op in self.cv.operations]
        opening, opening_table, opening_problems = self.opening()
        years, year_notes = self.tax_years()
        if self.missing_accounts:
            self.cv.errors.append(
                "correzioni: conti senza venue in [conti]: "
                + ", ".join(sorted(self.missing_accounts))
            )
        if self.missing_assets:
            self.cv.errors.append(
                "correzioni: asset senza voce in [asset]: "
                + ", ".join(sorted(self.missing_assets))
            )
        used_venues = {leg["venue"] for op in operations for leg in op["legs"]}
        venues = [
            {
                "name": venue.name,
                "kind": venue.kind,
                "custody": venue.custody,
                "tax_container": venue.tax_container,
                "stamp_duty_withheld": venue.stamp_duty_withheld,
                "archived": venue.archived,
                "note": venue.note,
            }
            for venue in self.c.venues.values()
            if venue.name in used_venues
        ]
        assets = [
            {
                "symbol": asset.symbol,
                "name": asset.name,
                "kind": asset.kind,
                "coingecko_id": asset.coingecko_id,
                "manual": asset.manual,
                "swap_relevant_from": asset.swap_relevant_from,
                "note": asset.note,
            }
            for asset in sorted(
                self.asset_defs.values(), key=lambda a: a.symbol.lower()
            )
        ]
        prices = self.prices()
        digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.opening_table = opening_table
        self.opening_problems = opening_problems
        self.year_notes = year_notes
        return {
            "format": FORMAT,
            "generator": "tools/crypto/excel_to_registry.py",
            "source": {"file": self.source.name, "sha256": digest},
            "venues": venues,
            "assets": assets,
            "operations": operations,
            "tax_opening": opening,
            "tax_years": years,
            **({"prices": prices} if prices else {}),
        }


# --------------------------------------------------------------------------- rapporto


def stored_balances(workbook) -> dict[tuple[str, str], Decimal]:
    """I saldi che la macro ha scritto nel foglio «Dati Complessivi»."""
    out = {}
    for row in read_table(workbook, "Dati Complessivi", "Tab_agg"):
        asset = row["Valuta"]
        if not asset:
            continue
        for column, value in row.data.items():
            if column in ("Valuta", "Totale") or value in (None, 0):
                continue
            out[(column, str(asset).strip())] = dec(value)
    return out


def md_table(header: list[str], rows: list[list[Any]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += [
        "| " + " | ".join("" if cell is None else str(cell) for cell in row) + " |"
        for row in rows
    ]
    return lines


def taxable_report(cv: Converter, registry: dict[str, Any]) -> list[str]:
    """Proventi e cessioni degli anni tassati per intero, da cui scegliere le esclusioni."""
    years = cv.c.raw.get("proventi", {}).get("anni_esclusioni", [])
    if not years:
        return []
    relevant = {
        a["symbol"]: date.fromisoformat(a["swap_relevant_from"])
        for a in registry["assets"]
        if a.get("swap_relevant_from")
    }
    lines = [
        "",
        "## Operazioni tassabili da cui scegliere le esclusioni",
        "",
        (
            "Proventi, cessioni e scambi verso asset marcati rilevanti. Per escluderne una si "
            "copia il riferimento in un blocco `[[escludi]]` del file di correzioni, con il "
            "motivo. Il valore in euro lo calcola l'app all'import, dai prezzi del giorno."
        ),
    ]
    for year in years:
        rows = []
        for op in cv.operations:
            if op.at_local.year != year:
                continue
            received = {leg.excel_asset for leg in op.legs if leg.role == "in"}
            taxable = (
                (op.kind == "reward" and (op.declared or op.exclusion))
                or op.kind == "sell"
                or (
                    op.kind == "swap"
                    and any(
                        symbol in relevant and op.at_local.date() >= relevant[symbol]
                        for symbol in received
                    )
                )
            )
            if not taxable:
                continue
            what = ", ".join(
                f"{leg.excel_asset} {text(leg.quantity)}"
                for leg in op.legs
                if leg.role != "fee"
            )
            state = f"esclusa: {op.exclusion[0]}" if op.exclusion else ""
            kind = op.kind + (f"/{op.subtype}" if op.subtype else "")
            rows.append(
                [
                    f"{op.at_local:%d/%m/%Y}",
                    kind,
                    what,
                    f"`{op.source_ref or op.row.ref}`",
                    state,
                ]
            )
        lines += ["", f"### {year} ({len(rows)})", ""]
        lines += md_table(["Data", "Tipo", "Movimento", "Riferimento", "Stato"], rows)
    return lines


def history_report(history: HistoryResult, registry: dict[str, Decimal]) -> list[str]:
    """La sezione del rapporto su un estratto: cosa conferma, corregge, toglie, aggiunge."""
    lines = [
        "",
        f"## Storico di {history.label}",
        "",
        (
            f"Righe lette in {len(history.events)} eventi (gli accrediti giornalieri sommati per "
            f"mese). Operazioni dell'Excel confermate {len(history.confirmed)}, corrette "
            f"{len(history.corrected)}, tolte {len(history.dropped)}, da verificare "
            f"{len(history.unresolved)}; operazioni nuove {len(history.added)}."
        ),
        "",
    ]
    for note in history.notes:
        lines.append(f"- {note}")
    if history.corrected:
        lines += ["", "Trasferimenti corretti con gli importi dell'estratto:", ""]
        lines += [f"- {item}" for item in history.corrected]
    if history.dropped:
        lines += [
            "",
            "Operazioni dell'Excel tolte perché l'estratto non le conferma:",
            "",
        ]
        lines += [f"- {item}" for item in history.dropped]
    if history.unresolved:
        lines += [
            "",
            "Operazioni dell'Excel con gambe anche altrove, non confermate:",
            "",
        ]
        lines += [f"- `{item}`" for item in history.unresolved]
    if history.added:
        counts = Counter(
            (op.kind + (f"/{op.subtype}" if op.subtype else ""), op.at_local.year)
            for op in history.added
        )
        years = sorted({year for _kind, year in counts})
        kinds = sorted({kind for kind, _year in counts})
        lines += ["", "Operazioni nuove per tipo e anno:", ""]
        lines += md_table(
            ["Tipo", *map(str, years)],
            [[k, *(counts[(k, y)] for y in years)] for k in kinds],
        )
        external = [
            op
            for op in history.added
            if op.kind == "transfer" and op.legs[0].excel_asset != "eur"
        ]
        if external:
            lines += ["", "Trasferimenti di cripto senza controparte nell'Excel:", ""]
            lines += [
                f"- {op.at_local:%d/%m/%Y %H:%M} {op.subtype}: "
                + ", ".join(
                    f"{leg.excel_asset} {text(leg.quantity)}" for leg in op.legs
                )
                + f" (`{op.source_ref}`)"
                for op in external
            ]
    lines += ["", f"Saldi a fine storia sul conto «{history.account}»:", ""]
    extract = binance_balances(history.events) if history.label == "Binance" else {}
    for asset in sorted(set(registry) | set(extract)):
        quantity = registry.get(asset, ZERO)
        if quantity == 0 and asset not in extract:
            continue
        side = (
            f", estratto {text(extract.get(asset, ZERO))}"
            if history.label == "Binance"
            else ""
        )
        lines.append(f"- {asset}: registro {text(quantity)}{side}")
    return lines


def write_report(
    converter: Converter, builder: Builder, registry: dict[str, Any], path: Path
) -> None:
    cv, c = converter, converter.c
    lines = [
        "# Rapporto della conversione dell'Excel delle cripto",
        "",
        (
            f"Excel: `{builder.source.name}` (sha256 `{registry['source']['sha256'][:16]}…`). "
            "Fuori da git: contiene cifre vere."
        ),
        "",
        "## Riepilogo",
        "",
    ]
    rows_in = sum(len(rows) for rows in cv.tables.values())
    lines.append(
        f"Righe lette {rows_in}, operazioni scritte {len(registry['operations'])}, "
        f"righe saltate {len(cv.skipped)}."
    )
    lines.append("")
    per_table: dict[str, Counter] = defaultdict(Counter)
    for op in cv.operations:
        per_table[op.row.table][op.kind + (f"/{op.subtype}" if op.subtype else "")] += 1
    lines += md_table(
        ["Tabella", "Righe", "Diventano"],
        [
            [
                name,
                len(cv.tables[name]),
                ", ".join(f"{k} {n}" for k, n in sorted(per_table[name].items())),
            ]
            for name in TABLE_ORDER
        ],
    )
    years = sorted({op.at_local.year for op in cv.operations})
    kinds = sorted({op.kind for op in cv.operations})
    counts = Counter((op.kind, op.at_local.year) for op in cv.operations)
    lines += ["", "### Operazioni per anno", ""]
    lines += md_table(
        ["Tipo", *map(str, years)],
        [[k, *(counts[(k, y)] for y in years)] for k in kinds],
    )

    lines += ["", "## Righe saltate", ""]
    reasons = Counter(reason for _ref, reason in cv.skipped)
    for reason, count in reasons.most_common():
        refs = [ref for ref, r in cv.skipped if r == reason]
        shown = ", ".join(f"`{ref}`" for ref in refs[:8]) + (
            " …" if len(refs) > 8 else ""
        )
        lines.append(f"- {reason} ({count}): {shown}")

    lines += ["", "## Riclassificate dal file di correzioni", ""]
    for op in cv.operations:
        if (
            op.row.id in c.reclassify
            or f"{op.row.table}#{op.row.number}" in c.reclassify
        ):
            lines.append(
                f"- `{op.row.ref}` → {op.kind}{'/' + op.subtype if op.subtype else ''}: {op.reason}"
            )

    lines += ["", "## Avvisi", ""]
    ids = Counter(row.id for rows in cv.tables.values() for row in rows if row.id)
    duplicated = sorted(i for i, n in ids.items() if n > 1)
    if duplicated:
        lines.append(
            "- ID ripetuti (il riferimento usa tabella e riga): "
            + ", ".join(f"`{i}`" for i in duplicated)
        )
    suffixed = sorted(i for i in ids if re.search(r"-\d+$", i))
    if suffixed:
        lines.append("- ID con suffisso: " + ", ".join(f"`{i}`" for i in suffixed))
    for note in cv.notes:
        lines.append(f"- {note}")
    same = [
        op.row.ref
        for op in cv.operations
        if op.kind == "transfer"
        and len({builder.venue(leg.account) for leg in op.legs if leg.role != "fee"})
        == 1
        and len([leg for leg in op.legs if leg.role != "fee"]) == 2
    ]
    if same:
        lines.append(
            f"- {len(same)} trasferimenti fra conti dell'Excel che finiscono sulla stessa venue e rete: "
            + ", ".join(f"`{r}`" for r in same[:10])
            + (" …" if len(same) > 10 else "")
        )
    containers = [v.name for v in c.venues.values() if not v.tax_container]
    if containers:
        lines.append("- Venue senza contenitore dichiarativo: " + ", ".join(containers))

    lines += [
        "",
        "## Saldi: registro contro Excel",
        "",
        (
            "Il registro (somma delle gambe) contro la macro `_Aggrega_dati` riscritta qui, a fine "
            "storia e a fine di ogni anno, per conto dell'Excel. Le quote delle pool e la posizione "
            "del prestito non sono contate dalla macro e si elencano a parte; le altre differenze "
            "attese vengono dal prestito (la macro non lo contava) e dalle righe saltate."
        ),
        "",
    ]
    uncounted = {*c.pools.values(), c.loan_asset}
    for year in [*years[:-1], None]:
        until = datetime(year, 12, 31, 23, 59, 59) if year else None
        diff = differences(
            registry_balances(cv.operations, until), excel_balances(cv.tables, until)
        )
        label = f"31/12/{year}" if year else "oggi"
        held = [
            f"{asset} {text(a)}"
            for (_account, asset), a, _b, _d in diff
            if asset in uncounted
        ]
        diff = [item for item in diff if item[0][1] not in uncounted]
        tail = f" (quote non contate dalla macro: {', '.join(held)})" if held else ""
        if not diff:
            lines.append(f"- {label}: nessuna differenza{tail}")
            continue
        lines.append(f"- {label}: {len(diff)} differenze{tail}")
        lines += [
            f"  - {account} {asset}: registro {text(a)}, Excel {text(b)}, differenza {text(d)}"
            for (account, asset), a, b, d in diff
        ]
    # Il foglio conserva l'ultimo calcolo della macro, a una data che non dice: si
    # cerca l'istante in cui i movimenti lo riproducono meglio.
    stored = stored_balances(cv.wb)
    moments = sorted({op.at_local for op in cv.operations})
    scored = [
        (
            len(
                differences(excel_balances(cv.tables, moment), stored, Decimal("1e-9"))
            ),
            moment,
        )
        for moment in moments
    ]
    best_count, best_moment = min(
        scored, key=lambda item: (item[0], -item[1].timestamp())
    )
    lines += [
        "",
        (
            "Il foglio «Dati Complessivi» conserva l'ultimo calcolo della macro. I movimenti lo "
            f"riproducono meglio al {best_moment:%d/%m/%Y %H:%M}, con {best_count} differenze oltre 1e-9:"
        ),
        "",
    ]
    lines += [
        f"- {account} {asset}: movimenti {text(a)}, foglio {text(b)}, differenza {text(d)}"
        for (account, asset), a, b, d in differences(
            excel_balances(cv.tables, best_moment), stored, Decimal("1e-9")
        )
    ] or ["- nessuna"]

    lines += taxable_report(cv, registry)

    for history in cv.histories:
        held: dict[str, Decimal] = defaultdict(Decimal)
        for (account, asset), quantity in registry_balances(cv.operations).items():
            if account == history.account:
                held[asset] += quantity
        lines += history_report(history, held)

    lines += ["", "## Saldi a oggi per venue", ""]
    per_venue: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for (account, asset), quantity in registry_balances(cv.operations).items():
        venue, _network = builder.venue(account)
        per_venue[venue][asset] += quantity
    for venue in sorted(per_venue):
        held = {a: q for a, q in per_venue[venue].items() if q != 0}
        archived = c.venues[venue].archived if venue in c.venues else False
        state = " (archiviata)" if archived else ""
        if not held:
            lines.append(f"- **{venue}**{state}: vuota")
        else:
            lines.append(
                f"- **{venue}**{state}: "
                + ", ".join(f"{a} {text(q)}" for a, q in sorted(held.items()))
            )

    lines += [
        "",
        f"## Strati di apertura ({c.tax_start_local.isoformat()} ora italiana)",
        "",
        "Costo dall'Excel, quantità dal registro all'istante d'inizio.",
        "",
    ]
    lines += md_table(
        ["Asset", "Strato", "Data", "Quantità Excel", "Quantità registro", "Costo €"],
        builder.opening_table,
    )
    total = sum(
        (Decimal(lot["cost_eur"]) for lot in registry["tax_opening"]["lots"]), ZERO
    )
    lines += ["", f"Costo totale degli strati di apertura: {text(cents(total))} €.", ""]
    for problem in builder.opening_problems:
        lines.append(f"- {problem}")

    lines += ["", "## Anni chiusi", ""]
    for year in registry["tax_years"]:
        lines.append(
            f"- **{year['year']}**: proventi {year['income_eur']} €; bollo per strato "
            f"{year['stamp_duty_per_lot_eur'] or '—'} €"
        )
        for item in year["containers"]:
            fields = ", ".join(f"{k} {v}" for k, v in item.items() if k != "container")
            lines.append(f"  - {item['container']}: {fields}")
    for note in builder.year_notes:
        lines.append(f"- {note}")

    lines += ["", "## Asset", ""]
    lines += md_table(
        ["Simbolo", "Nome", "Tipo", "CoinGecko", "Manuale"],
        [
            [
                a["symbol"],
                a["name"],
                a["kind"],
                a["coingecko_id"] or "",
                "sì" if a["manual"] else "",
            ]
            for a in registry["assets"]
        ],
    )
    lines += ["", "## Prezzi dell'Excel", ""]
    prices = registry.get("prices") or []
    if prices:
        lines += md_table(
            ["Asset", "Prezzi", "Dal", "Al"],
            [
                [
                    item["asset"],
                    len(item["points"]),
                    item["points"][0][0],
                    item["points"][-1][0],
                ]
                for item in prices
            ],
        )
        lines.append("")
    for note in getattr(builder, "price_notes", []):
        lines.append(f"- {note}")
    if cv.errors:
        lines += ["", "## Errori", ""] + [f"- {e}" for e in cv.errors]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------- main


_PRICE_POINT = re.compile(r'\[\s+("\d{4}-\d{2}-\d{2}"),\s+([-0-9.eE+]+)\s+\]')


def dump(registry: dict[str, Any]) -> str:
    """Il JSON indentato, con un punto di prezzo per riga invece di quattro."""
    text = json.dumps(registry, ensure_ascii=False, indent=2)
    return _PRICE_POINT.sub(r"[\1, \2]", text) + "\n"


def convert(
    excel: Path, corrections_path: Path
) -> tuple[Converter, Builder, dict[str, Any]]:
    import openpyxl

    workbook = openpyxl.load_workbook(excel, data_only=True)
    corrections = Corrections.load(corrections_path)
    converter = Converter(workbook, corrections)
    converter.convert()
    try:
        converter.histories_from_corrections(corrections_path.resolve().parent)
    except HistoryError as error:
        raise ConversionError(str(error)) from error
    converter.apply_exclusions()
    builder = Builder(converter, excel)
    registry = builder.build()
    return converter, builder, registry


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("excel", type=Path, help="percorso dell'Excel (.xlsm)")
    parser.add_argument("--correzioni", type=Path, help="file di correzioni (TOML)")
    parser.add_argument("--out", type=Path, help="registro da scrivere (JSON)")
    parser.add_argument("--rapporto", type=Path, help="rapporto da scrivere (Markdown)")
    args = parser.parse_args(argv)
    folder = args.excel.resolve().parent
    corrections = args.correzioni or folder / "correzioni.toml"
    out = args.out or folder / "registro.json"
    report = args.rapporto or folder / "rapporto.md"
    if not corrections.exists():
        print(f"manca il file di correzioni: {corrections}", file=sys.stderr)
        return 1
    try:
        converter, builder, registry = convert(args.excel, corrections)
    except ConversionError as error:
        print(f"conversione interrotta: {error}", file=sys.stderr)
        return 1
    write_report(converter, builder, registry, report)
    print(f"rapporto → {report}")
    if converter.errors:
        # Un registro con conti o asset non mappati porterebbe nomi sbagliati
        # nell'app: si scrive solo il rapporto, che elenca cosa manca.
        for error in converter.errors:
            print(f"ERRORE: {error}", file=sys.stderr)
        return 1
    out.write_text(dump(registry), encoding="utf-8")
    print(f"{len(registry['operations'])} operazioni → {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
