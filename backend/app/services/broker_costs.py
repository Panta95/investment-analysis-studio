"""Quanto costa un eseguito presso un intermediario.

Un solo posto conosce la formula, e una formula sola basta per tutti i broker:

    commissione = min(max(pct% x importo, minimo), massimo) + fissa

Fineco usa i tre di mezzo (0,19%, minimo 2,95, massimo 19); Directa la sola fissa
(5 euro); Degiro fissa e percentuale (2 euro + 0,03%), senza soglie. Un conto che
non dichiara niente ha tutti i campi a zero, e allora la commissione e' zero: la app
non inventa un costo che non le e' stato detto, e si comporta come prima.

Il tetto e' NULL, non zero, quando non c'e': un massimo a zero azzererebbe la parte
percentuale, che e' l'opposto di "nessun tetto".
"""

from __future__ import annotations

from typing import Any

#: Sotto quale importo un acquisto non vale la commissione che paga. Non e' una soglia
#: assoluta ma un'incidenza: 2,95 euro su 40 sono il 7%, e si mangiano in un colpo
#: piu' di quanto quell'acquisto possa rendere in un anno. Sopra questa quota, il
#: livellamento accorpa l'acquisto su un altro strumento invece di eseguirlo.
MAX_FEE_INCIDENCE_PCT = 5.0


def commission(amount: float, account: Any | None) -> float:
    """La commissione su una singola operazione, in euro, sempre >= 0.

    'amount' e' il controvalore dell'operazione: il segno non conta (una vendita costa
    quanto un acquisto), quindi si lavora sul valore assoluto.
    """
    if account is None:
        return 0.0

    size = abs(float(amount or 0))
    if size <= 0:
        return 0.0

    fixed = max(float(_field(account, "fee_fixed") or 0), 0.0)
    pct = max(float(_field(account, "fee_pct") or 0), 0.0)
    minimum = max(float(_field(account, "fee_min") or 0), 0.0)
    maximum = _field(account, "fee_max")

    variable = size * pct / 100.0
    variable = max(variable, minimum)
    if maximum is not None:
        variable = min(variable, max(float(maximum), 0.0))

    return round(variable + fixed, 2)


def total_commission(amounts: list[float], account: Any | None) -> float:
    """Quanto costano N operazioni. Ogni eseguito paga la sua: e' questo il motivo
    per cui spezzare un acquisto in sei rate non e' gratis."""
    return round(sum(commission(amount, account) for amount in amounts), 2)


def is_worth_executing(amount: float, account: Any | None) -> bool:
    """L'operazione ripaga la propria commissione?

    Non e' una soglia in euro (che dipenderebbe da quanto sei ricco) ma un'incidenza:
    quanto della cifra se ne va in commissione appena la si esegue.
    """
    size = abs(float(amount or 0))
    if size <= 0:
        return False
    fee = commission(size, account)
    if fee <= 0:
        return True
    return fee / size * 100.0 <= MAX_FEE_INCIDENCE_PCT


def fee_incidence_pct(amount: float, account: Any | None) -> float | None:
    """Quanto pesa la commissione sull'operazione, in percentuale. None se gratis."""
    size = abs(float(amount or 0))
    if size <= 0:
        return None
    fee = commission(size, account)
    if fee <= 0:
        return None
    return round(fee / size * 100.0, 2)


def allows_fractions(account: Any | None) -> bool:
    """Il broker vende frazioni di quota? Chi non lo dice, si', come prima."""
    if account is None:
        return True
    value = _field(account, "fractional_shares")
    return True if value is None else bool(value)


def has_costs(account: Any | None) -> bool:
    """Il conto dichiara un costo? Serve a decidere se mostrare o no le colonne."""
    return commission(10_000.0, account) > 0


def _field(account: Any, name: str) -> Any:
    """I conti arrivano qui sia come righe di database (dict) sia come AccountSummary."""
    if isinstance(account, dict):
        return account.get(name)
    return getattr(account, name, None)
