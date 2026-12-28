"""Etichette brevi per la legenda dell'analisi.

La chiave dati di una serie (`analysis_key`) e' l'ISIN per gli strumenti
Morningstar e il nome per i portafogli: illeggibile in legenda. Qui si ricava
l'etichetta *di visualizzazione* — ticker dove esiste, nome abbreviato
altrimenti — senza toccare la chiave, che resta l'accessore stabile dei dati.
"""

from __future__ import annotations

import re

from app.services.text import clean_text

# Categorie per cui il ticker e' l'identita' naturale in legenda. I fondi a
# gestione attiva e le obbligazioni non ci sono: un ticker non ce l'hanno (o non
# dice niente), e vanno col nome abbreviato.
_TICKER_CATEGORIES = frozenset({"etf", "stock", "equity", "index"})

# Token emittente iniziali: "iShares Core MSCI World" -> "Core MSCI World". Solo
# in testa, e solo se combaciano: un nome che non inizia con un emittente noto
# resta intatto.
_ISSUER_TOKENS = frozenset(
    {
        "ishares",
        "vanguard",
        "amundi",
        "xtrackers",
        "spdr",
        "lyxor",
        "invesco",
        "fidelity",
        "ubs",
        "hsbc",
        "jpmorgan",
        "jpm",
        "blackrock",
        "wisdomtree",
        "vaneck",
        "franklin",
        "pimco",
        "deka",
        "ossiam",
        "l&g",
        "lgim",
    }
)

# Token "involucro/classe" finali: si tolgono dalla coda finche' combaciano, cosi'
# "MSCI World UCITS ETF USD Acc" -> "MSCI World". Le parole di contenuto (World,
# Europe, 500...) non sono qui e restano.
_WRAPPER_TOKENS = frozenset(
    {
        "ucits",
        "etf",
        "etc",
        "etn",
        "fund",
        "acc",
        "accumulating",
        "accumulation",
        "dist",
        "distributing",
        "distribution",
        "inc",
        "income",
        "hedged",
        "hedge",
        "class",
        "shares",
        "share",
        "reg",
        "registered",
    }
)

_CURRENCY_TOKENS = frozenset(
    {
        "usd",
        "eur",
        "gbp",
        "chf",
        "jpy",
        "cad",
        "aud",
        "sek",
        "nok",
        "dkk",
        "hkd",
        "sgd",
    }
)

# Codici di classe: "1C", "2D", "A", "H", "R", oppure lettera+valuta gia' coperta
# a parte. Una sigla corta e' quasi sempre una classe, non contenuto.
_SHARE_CLASS_RE = re.compile(r"^\d*[a-z]{1,2}$")

_MAX_LABEL_LEN = 24


def _token_key(token: str) -> str:
    return re.sub(r"[^a-z0-9&]", "", token.lower())


def _is_trailing_noise(token: str) -> bool:
    key = _token_key(token)
    if not key:
        return True
    return (
        key in _WRAPPER_TOKENS
        or key in _CURRENCY_TOKENS
        or bool(_SHARE_CLASS_RE.match(key))
    )


def _truncate(text: str) -> str:
    if len(text) <= _MAX_LABEL_LEN:
        return text
    cut = text[:_MAX_LABEL_LEN].rstrip()
    # Non spezzare una parola a meta': si torna all'ultimo spazio, se c'e'.
    if " " in cut:
        cut = cut[: cut.rfind(" ")].rstrip()
    return f"{cut}…"


def abbreviate_name(name: str | None) -> str:
    """Nome accorciato e leggibile per la legenda.

    Toglie l'emittente in testa e gli involucri/classe in coda, poi tronca. Se
    tutto risultasse rimosso (nome fatto di soli involucri) si tiene il nome
    ripulito dalle parentesi, per non restare senza etichetta.
    """
    cleaned = clean_text(name)
    if not cleaned:
        return ""

    # Le parentesi portano quasi solo classe/valuta ("(Acc)", "(EUR Hedged)").
    without_parens = re.sub(r"\s*\([^)]*\)", " ", cleaned)
    without_parens = re.sub(r"\s+", " ", without_parens).strip()

    tokens = without_parens.split(" ") if without_parens else []

    # Un solo token emittente in testa: "Vanguard S&P 500" -> "S&P 500", ma non
    # si mangia un secondo token se pure quello e' un emittente (raro).
    if tokens and _token_key(tokens[0]) in _ISSUER_TOKENS:
        tokens = tokens[1:]

    while tokens and _is_trailing_noise(tokens[-1]):
        tokens.pop()

    result = " ".join(tokens).strip()
    if not result:
        result = without_parens or cleaned
    return _truncate(result)


def legend_label(
    *,
    provider: str | None,
    symbol: str,
    category: str | None,
    ticker: str | None,
    name: str | None,
) -> str:
    """Etichetta di legenda: ticker per ETF/azioni/indici, nome breve altrimenti."""
    cat = (category or "").strip().lower()
    clean_ticker = clean_text(ticker)
    if cat in _TICKER_CATEGORIES and clean_ticker:
        return clean_ticker

    short = abbreviate_name(name)
    if short:
        return short
    return clean_ticker or clean_text(name) or symbol
