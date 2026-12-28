"""La forma di un ISIN: due lettere, nove caratteri alfanumerici, una cifra.

Distingue un ISIN da un ticker, non dice se e' valido: il codice di controllo lo
verifica instrument_search.normalize_isin.
"""

from __future__ import annotations

import re

ISIN_SHAPE = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")
