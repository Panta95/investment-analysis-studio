"""Shared identity and display labels for holdings and overlap calculations."""

from typing import Any


def is_company(row: dict[str, Any]) -> bool:
    """Questa riga del sottostante e' una societa' identificabile?

    Il criterio e' strutturale, non linguistico: **serve un ISIN o un ticker**. Nessuna
    ricerca di "cash" o "collateral" nel nome, che sbaglierebbe lingua e maiuscole e un
    giorno scarterebbe una societa' vera che si chiama Cash & Co.

    Sui dati veri regge: ogni titolo ha almeno un identificativo -- perfino i future
    ("Euro Stoxx 50 Sep 26" ha un ISIN) -- mentre liquidita', crediti e collaterale non
    ne hanno nessuno ("USD - Spendable Cash", "HKD - Other Payables/Receivables").

    Ed e' la stessa regola che governa gia' l'identita': `company_key` senza ISIN e
    senza ticker ripiega sul *nome*, ed e' cosi' che due ETF si ritrovavano ad avere
    "USD - Spendable Cash" come societa' in comune -- una sovrapposizione di liquidita'
    spacciata per sovrapposizione azionaria.
    """
    isin = str(row.get("isin") or "").strip()
    symbol = str(row.get("symbol") or "").strip()
    return bool(isin or symbol)


def company_key(row: dict[str, Any]) -> str:
    isin = str(row.get("isin") or "").strip().upper()
    if isin:
        return f"isin:{isin}"
    name = str(row.get("name") or "").strip().lower()
    if name:
        return f"name:{name}"
    symbol = str(row.get("symbol") or "").strip().upper()
    return f"symbol:{symbol or 'sconosciuto'}"


def normalized_label(value: Any) -> str:
    text = str(value or "").strip()
    if not text or text.lower() in {"n.d.", "n.d", "n/a", "na", "-", "--", "unknown"}:
        return "Non classificato"
    return text
