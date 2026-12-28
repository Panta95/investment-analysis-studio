"""Gli estratti degli exchange, letti per completare il registro dell'Excel.

Usato da ``excel_to_registry.py`` (docs/technical/cripto.md §8.3). Ogni
lettore trasforma un estratto in **eventi**: un fatto del registro con le gambe nei
simboli dell'Excel e l'istante in ora italiana, come le righe dell'Excel, cosi'
l'abbinamento con le operazioni dell'Excel avviene sugli stessi termini.

- **Binance**: lo storico delle transazioni (tutto il conto Spot) e l'estratto dei
  prelievi, che separa importo e commissione. Lo storico conta i prelievi al lordo.
- **Nexo**: lo storico del conto principale. Gli scambi su Nexo Pro non ci sono: restano
  quelli dell'Excel.

Interessi e commissioni da referral, che arrivano ogni giorno, diventano **un provento
al mese** per moneta, da valutare al prezzo medio del mese (docs/technical/cripto.md §5.3).
"""

from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

ZERO = Decimal(0)


class HistoryError(Exception):
    """Un estratto con una forma o un'operazione che il lettore non conosce."""


@dataclass
class Event:
    source: str  # binance | nexo
    at_local: datetime  # ora italiana, senza fuso
    kind: str
    legs: list[tuple[str, Decimal, str]]  # (simbolo dell'Excel, quantita', ruolo)
    ref: str
    family: str  # per l'abbinamento: trade, transfer, reward...
    subtype: str | None = None
    reason: str | None = None
    note: str | None = None
    valuation: str | None = None  # daily_close | month_average
    #: Nei prelievi: quanto e' partito davvero, senza la commissione.
    sent: Decimal | None = None
    lines: list[int] = field(default_factory=list)

    def net(self) -> dict[str, Decimal]:
        out: dict[str, Decimal] = defaultdict(Decimal)
        for asset, quantity, _role in self.legs:
            out[asset] += quantity
        return {asset: quantity for asset, quantity in out.items() if quantity != 0}


def _rows(path: Path) -> list[tuple[int, dict[str, str]]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [
            (number, row) for number, row in enumerate(csv.DictReader(handle), start=2)
        ]


def _one(folder: Path, pattern: str, exclude: str | None = None) -> Path | None:
    found = sorted(
        path for path in folder.glob(pattern) if not (exclude and exclude in path.name)
    )
    return found[-1] if found else None


def _span(lines: list[int]) -> str:
    lines = sorted(lines)
    return f"{lines[0]}" if len(lines) == 1 else f"{lines[0]}-{lines[-1]}"


def trade_kind(legs: list[tuple[str, Decimal, str]], fiat: str = "eur") -> str:
    out = {asset for asset, quantity, role in legs if role == "out" and quantity < 0}
    got = {asset for asset, quantity, role in legs if role == "in" and quantity > 0}
    if fiat in out and fiat not in got:
        return "buy"
    if fiat in got and fiat not in out:
        return "sell"
    return "swap"


def monthly(events: list[Event], source: str, name: str, family: str) -> list[Event]:
    """Un evento al mese per (moneta, sottotipo), all'istante della prima riga.

    La prima, non l'ultima: chi converte gli accrediti giorno per giorno (il
    cashback in USDC di Binance) spenderebbe nel mese quantita' che il registro
    fa arrivare solo alla fine, e il motore LIFO le vedrebbe cedute oltre gli
    strati (verificato il 14/11/2026 sul registro vero).
    """
    groups: dict[tuple, list[Event]] = defaultdict(list)
    for event in events:
        asset = event.legs[0][0]
        groups[(event.at_local.strftime("%Y-%m"), asset, event.subtype)].append(event)
    out = []
    for (month, asset, subtype), items in sorted(groups.items()):
        quantity = sum((item.legs[0][1] for item in items), ZERO)
        lines = [line for item in items for line in item.lines]
        out.append(
            Event(
                source=source,
                at_local=min(item.at_local for item in items),
                kind="reward",
                legs=[(asset, quantity, "in")],
                # mese/moneta/tipo: stabile anche se un nuovo estratto sposta le righe
                ref=f"{name}#{month}/{asset}/{subtype}",
                family=family,
                subtype=subtype,
                note=f"{len(items)} accrediti di {month} sommati",
                valuation="month_average",
                lines=lines,
            )
        )
    return out


# --------------------------------------------------------------------------- Binance

BINANCE_INTERNAL = {
    "Simple Earn Locked Subscription",
    "Simple Earn Locked Redemption",
    "Simple Earn Flexible Subscription",
    "Simple Earn Flexible Redemption",
    "Launchpool Subscription/Redemption",
    "Staking Purchase",
    "Staking Redemption",
}
BINANCE_TRADE = {
    "Transaction Buy",
    "Transaction Spend",
    "Transaction Fee",
    "Transaction Sold",
    "Transaction Revenue",
}
BINANCE_AIRDROPS = {
    "HODLer Airdrops Distribution",
    "Launchpool Airdrop - System Distribution",
    "Launchpool Airdrop - User Claim Distribution",
    "Megadrop Rewards",
    "Airdrop Assets",
}
BINANCE_DAILY = {
    "Simple Earn Locked Rewards": "interest",
    "Simple Earn Flexible Interest": "interest",
    "Referral Commission": "cashback",
    "Staking Rewards": "staking",
}
BINANCE_EUR_FEES = {
    "Tax Payment": "imposta di bollo trattenuta da Binance",
    "Asset Recovery": "recupero di Binance",
    "Fund Recovery": "recupero di Binance",
}


@dataclass
class BinanceSettings:
    folder: Path
    offset_hours: int = 1  # gli estratti sono in UTC+1 fisso
    #: Simbolo di Binance → (simbolo dell'Excel, fino a quando vale).
    aliases: dict[str, tuple[str, datetime | None]] = field(default_factory=dict)
    tz: ZoneInfo = field(default_factory=lambda: ZoneInfo("Europe/Rome"))


def read_binance(settings: BinanceSettings) -> tuple[list[Event], list[str]]:
    """Eventi dallo storico delle transazioni e dall'estratto dei prelievi."""
    history = _one(settings.folder, "Binance-Transaction-History-*.csv")
    if history is None:
        raise HistoryError(f"manca lo storico delle transazioni in {settings.folder}")
    withdrawals_path = _one(settings.folder, "Binance-Withdraw-History-*.csv")
    source_tz = timezone(timedelta(hours=settings.offset_hours))
    name = "Binance-Transaction-History"
    notes: list[str] = []

    def local(text: str) -> datetime:
        moment = datetime.fromisoformat(text).replace(tzinfo=source_tz)
        return moment.astimezone(settings.tz).replace(tzinfo=None)

    def symbol(coin: str, moment: datetime) -> str:
        alias = settings.aliases.get(coin)
        if alias and (alias[1] is None or moment < alias[1]):
            return alias[0]
        return "eur" if coin in ("EUR", "EURX") else coin

    rows = _rows(history)
    accounts = {row.get("Account") for _n, row in rows}
    if accounts - {"Spot"}:
        notes.append(
            f"storico con conti diversi da Spot: {sorted(accounts - {'Spot'})}"
        )
    withdrawals = []
    if withdrawals_path:
        for number, row in _rows(withdrawals_path):
            if row.get("Status") != "Completed":
                continue
            withdrawals.append(
                {
                    "line": number,
                    "at": local(row["Time"]),
                    "coin": row["Coin"],
                    "amount": Decimal(row["Amount"]),
                    "fee": Decimal(row["Fee"]),
                    "used": False,
                }
            )
    events: list[Event] = []
    daily: list[Event] = []
    trades: dict[str, list[tuple[int, dict]]] = defaultdict(list)
    converts: list[tuple[int, dict]] = []
    dust: dict[str, list[tuple[int, dict]]] = defaultdict(list)
    unknown: dict[str, int] = defaultdict(int)
    last = max(local(row["Time"]) for _n, row in rows)
    for number, row in rows:
        operation = row["Operation"]
        moment = local(row["Time"])
        change = Decimal(row["Change"])
        coin = symbol(row["Coin"], moment)
        if operation in BINANCE_INTERNAL:
            continue
        if operation in BINANCE_TRADE:
            trades[row["Time"]].append((number, row))
        elif operation == "Binance Convert":
            converts.append((number, row))
        elif operation == "Small Assets Exchange BNB":
            dust[row["Time"]].append((number, row))
        elif operation in BINANCE_DAILY:
            daily.append(
                Event(
                    "binance",
                    moment,
                    "reward",
                    [(coin, change, "in")],
                    f"{name}#{number}",
                    "reward",
                    subtype=BINANCE_DAILY[operation],
                    lines=[number],
                )
            )
        elif operation in BINANCE_AIRDROPS:
            events.append(
                Event(
                    "binance",
                    moment,
                    "reward",
                    [(coin, change, "in")],
                    f"{name}#{number}",
                    "reward",
                    subtype="airdrop",
                    note=operation,
                    valuation="daily_close",
                    lines=[number],
                )
            )
        elif operation in ("Deposit", "Fiat Deposit"):
            events.append(
                Event(
                    "binance",
                    moment,
                    "transfer",
                    [(coin, change, "in")],
                    f"{name}#{number}",
                    "transfer",
                    subtype="deposit",
                    lines=[number],
                )
            )
        elif operation in ("Withdraw", "Fiat Withdrawal"):
            gross = -change
            match = next(
                (
                    item
                    for item in withdrawals
                    if not item["used"]
                    and symbol(item["coin"], item["at"]) == coin
                    and item["amount"] + item["fee"] == gross
                    and abs(item["at"] - moment) <= timedelta(hours=2)
                ),
                None,
            )
            if match:
                match["used"] = True
                legs = [(coin, -match["amount"], "out")]
                if match["fee"]:
                    legs.append((coin, -match["fee"], "fee"))
                sent = match["amount"]
            else:
                legs, sent = [(coin, change, "out")], gross
            events.append(
                Event(
                    "binance",
                    moment,
                    "transfer",
                    legs,
                    f"{name}#{number}",
                    "transfer",
                    subtype="withdrawal",
                    sent=sent,
                    lines=[number],
                )
            )
        elif operation in BINANCE_EUR_FEES:
            events.append(
                Event(
                    "binance",
                    moment,
                    "fee",
                    [(coin, change, "fee")],
                    f"{name}#{number}",
                    "fee",
                    reason=BINANCE_EUR_FEES[operation],
                    lines=[number],
                )
            )
        elif operation == "Tax Liquidation":
            events.append(
                Event(
                    "binance",
                    moment,
                    "sell",
                    [(coin, change, "out")],
                    f"{name}#{number}",
                    "tax",
                    subtype="payment",
                    reason="BNB venduto da Binance per pagare l'imposta di bollo",
                    note="cessione: l'incasso va subito all'imposta, gli euro non passano dal conto",
                    valuation="daily_close",
                    lines=[number],
                )
            )
        elif operation == "Distribution":
            events.append(
                Event(
                    "binance",
                    moment,
                    "adjustment",
                    [(coin, change, "in" if change > 0 else "out")],
                    f"{name}#{number}",
                    "adjustment",
                    reason=f"distribuzione di Binance: {row.get('Remark') or ''}".strip(),
                    lines=[number],
                )
            )
        else:
            unknown[operation] += 1
    if unknown:
        raise HistoryError(f"operazioni di Binance sconosciute: {dict(unknown)}")

    def legs_of(items: list[tuple[int, dict]]) -> list[tuple[str, Decimal, str]]:
        totals: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
        for _number, row in items:
            change = Decimal(row["Change"])
            role = (
                "fee"
                if row["Operation"] == "Transaction Fee"
                else ("in" if change > 0 else "out")
            )
            totals[(symbol(row["Coin"], local(row["Time"])), role)] += change
        return [
            (asset, quantity, role)
            for (asset, role), quantity in totals.items()
            if quantity
        ]

    for time, items in trades.items():
        legs = legs_of(items)
        lines = [number for number, _row in items]
        events.append(
            Event(
                "binance",
                local(time),
                trade_kind(legs),
                legs,
                f"{name}#{_span(lines)}",
                "trade",
                lines=lines,
            )
        )
    for time, items in dust.items():
        legs = legs_of(items)
        lines = [number for number, _row in items]
        events.append(
            Event(
                "binance",
                local(time),
                "swap",
                legs,
                f"{name}#{_span(lines)}",
                "trade",
                subtype="dust",
                reason="conversione della polvere",
                lines=lines,
            )
        )
    # Binance Convert scrive i due lati a un secondo di distanza.
    converts.sort(key=lambda item: item[1]["Time"])
    cluster: list[tuple[int, dict]] = []
    for item in [*converts, None]:
        if item and cluster:
            gap = datetime.fromisoformat(item[1]["Time"]) - datetime.fromisoformat(
                cluster[-1][1]["Time"]
            )
            if gap <= timedelta(seconds=2):
                cluster.append(item)
                continue
        if cluster:
            legs = legs_of(cluster)
            lines = [number for number, _row in cluster]
            events.append(
                Event(
                    "binance",
                    local(cluster[0][1]["Time"]),
                    trade_kind(legs),
                    legs,
                    f"{name}#{_span(lines)}",
                    "trade",
                    subtype="convert",
                    lines=lines,
                )
            )
            if len({quantity > 0 for _a, quantity, _r in legs}) < 2:
                notes.append(f"conversione con un lato solo: {name}#{_span(lines)}")
        cluster = [item] if item else []
    events += monthly(daily, "binance", name, "reward")
    # Prelievi successivi all'ultima riga dello storico: solo nell'estratto dei prelievi.
    for item in withdrawals:
        if item["used"]:
            continue
        if item["at"] <= last:
            notes.append(
                f"prelievo nell'estratto ma non nello storico: Binance-Withdraw-History#{item['line']}"
            )
            continue
        coin = symbol(item["coin"], item["at"])
        legs = [(coin, -item["amount"], "out")]
        if item["fee"]:
            legs.append((coin, -item["fee"], "fee"))
        events.append(
            Event(
                "binance",
                item["at"],
                "transfer",
                legs,
                f"Binance-Withdraw-History#{item['line']}",
                "transfer",
                subtype="withdrawal",
                sent=item["amount"],
                note="dopo l'ultima riga dello storico delle transazioni",
                lines=[item["line"]],
            )
        )
    events.sort(key=lambda event: (event.at_local, event.ref))
    return events, notes


def binance_balances(events: list[Event]) -> dict[str, Decimal]:
    out: dict[str, Decimal] = defaultdict(Decimal)
    for event in events:
        for asset, quantity in event.net().items():
            out[asset] += quantity
    return {asset: quantity for asset, quantity in out.items() if quantity != 0}


# --------------------------------------------------------------------------- Nexo

NEXO_INTERNAL = {
    "Locking Term Deposit",
    "Unlocking Term Deposit",
    "Transfer To Pro Wallet",
    "Transfer From Pro Wallet",
    # EUR → EURX: lo stesso euro, cambia solo il nome nel conto
    "Exchange Deposited On",
}


@dataclass
class NexoSettings:
    folder: Path
    tz: ZoneInfo = field(default_factory=lambda: ZoneInfo("Europe/Rome"))


def read_nexo(settings: NexoSettings) -> tuple[list[Event], list[str]]:
    path = _one(settings.folder, "nexo_transactions_*.csv")
    if path is None:
        raise HistoryError(f"manca lo storico di Nexo in {settings.folder}")
    name = "nexo_transactions"
    notes: list[str] = []
    events: list[Event] = []
    daily: list[Event] = []
    unknown: dict[str, int] = defaultdict(int)

    def local(text: str) -> datetime:
        moment = datetime.fromisoformat(text).replace(tzinfo=UTC)
        return moment.astimezone(settings.tz).replace(tzinfo=None)

    def symbol(coin: str) -> str:
        return "eur" if coin in ("EUR", "EURX") else coin

    def amount(text: str) -> Decimal:
        return Decimal(text.replace(",", ""))

    for number, row in _rows(path):
        kind = row["Type"]
        if not row["Details"].startswith("approved"):
            notes.append(
                f"{name}#{number}: stato «{row['Details'].split(' / ')[0]}», saltata"
            )
            continue
        moment = local(row["Date / Time (UTC)"])
        coin = symbol(row["Input Currency"])
        quantity = amount(row["Input Amount"])
        if kind in NEXO_INTERNAL:
            continue
        if kind in ("Interest", "Fixed Term Interest"):
            daily.append(
                Event(
                    "nexo",
                    moment,
                    "reward",
                    [(coin, quantity, "in")],
                    f"{name}#{row['Transaction']}",
                    "reward",
                    subtype="interest",
                    lines=[number],
                )
            )
        elif kind == "Referral Bonus":
            events.append(
                Event(
                    "nexo",
                    moment,
                    "reward",
                    [(coin, quantity, "in")],
                    f"{name}#{row['Transaction']}",
                    "reward",
                    subtype="cashback",
                    note=kind,
                    valuation="daily_close",
                    lines=[number],
                )
            )
        elif kind in ("Top up Crypto", "Deposit To Exchange"):
            events.append(
                Event(
                    "nexo",
                    moment,
                    "transfer",
                    [(coin, quantity, "in")],
                    f"{name}#{row['Transaction']}",
                    "transfer",
                    subtype="deposit",
                    lines=[number],
                )
            )
        elif kind == "Withdrawal":
            events.append(
                Event(
                    "nexo",
                    moment,
                    "transfer",
                    [(coin, quantity, "out")],
                    f"{name}#{row['Transaction']}",
                    "transfer",
                    subtype="withdrawal",
                    sent=-quantity,
                    lines=[number],
                )
            )
        else:
            unknown[kind] += 1
    if unknown:
        raise HistoryError(f"operazioni di Nexo sconosciute: {dict(unknown)}")
    events += monthly(daily, "nexo", name, "reward")
    events.sort(key=lambda event: (event.at_local, event.ref))
    return events, notes
