from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from app.db.connection import get_connection
from app.services.price_validation import validate_history, validate_quote

# Shared by coverage and every operational history read. Exclusions remain a
# separate user decision; malformed legacy observations are never usable prices.
# Pure SQL, equivalent to price_validation.usable_price/valid_price_date: no
# Python callback per row. A finite REAL is within +-DBL_MAX (NaN is stored as
# NULL); 'now' + 14 hours is source_today(), the latest calendar day on Earth.
_FINITE = "typeof({0}) IN ('integer','real') AND abs({0}) <= 1.7976931348623157e308"
_USABLE = f"""{_FINITE.format("close")}
    AND (close > 0 OR (close = 0 AND provider = 'manual' AND (
        SELECT instrument_type FROM instrument_cards WHERE id=prices.symbol
    ) IN ('bond', 'certificate')))
    AND (adj_close IS NULL OR ({_FINITE.format("adj_close")} AND adj_close > 0))
    AND trade_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
    AND date(trade_date) = trade_date AND trade_date <= date('now', '+14 hours')
    AND (provider != 'yahoo' OR adj_close IS NOT NULL)
    AND (provider != 'morningstar' OR adj_close IS NOT NULL OR NOT EXISTS (
        SELECT 1 FROM price_series_state st WHERE st.provider=prices.provider
        AND st.symbol=prices.symbol AND st.kind='history' AND st.price_basis='nav_total_return'))"""


def upsert_instrument(metadata: dict[str, str | None]) -> None:
    """Aggiorna i metadati di uno strumento, senza mai cancellare cio' che si sa.

    I COALESCE non sono una decorazione: un provider che non conosce un campo lo
    manda a NULL, e senza di loro quel NULL sovrascriveva il valore buono scritto
    da chi invece lo sapeva. E' cosi' che la valuta delle schede Morningstar
    finiva azzerata, e da li' i NAV in dollari venivano contati come euro.
    """
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO instruments (
                provider,
                symbol,
                display_name,
                currency,
                quote_type,
                exchange_name,
                last_synced_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(provider, symbol) DO UPDATE SET
                display_name = COALESCE(excluded.display_name, instruments.display_name),
                currency = COALESCE(excluded.currency, instruments.currency),
                quote_type = COALESCE(excluded.quote_type, instruments.quote_type),
                exchange_name = COALESCE(excluded.exchange_name, instruments.exchange_name),
                last_synced_at = excluded.last_synced_at
            """,
            (
                metadata["provider"],
                metadata["symbol"],
                metadata.get("display_name"),
                metadata.get("currency"),
                metadata.get("quote_type"),
                metadata.get("exchange_name"),
                metadata["last_synced_at"],
            ),
        )


def upsert_prices(
    provider: str,
    symbol: str,
    records: list[dict[str, str | float | None]],
    *,
    instrument_type: str | None = None,
) -> None:
    if provider == "manual" and instrument_type is None:
        with get_connection() as connection:
            card = connection.execute(
                "SELECT instrument_type FROM instrument_cards WHERE id=?", (symbol,)
            ).fetchone()
            instrument_type = card[0] if card else None
    report = validate_history(
        provider, symbol, records, minimal=True, instrument_type=instrument_type
    )
    report.require_valid()
    records = report.rows
    with get_connection() as connection:
        connection.executemany(
            """
            INSERT INTO prices (
                provider,
                symbol,
                trade_date,
                open,
                high,
                low,
                close,
                adj_close,
                volume,
                fetched_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(provider, symbol, trade_date) DO UPDATE SET
                open = excluded.open,
                high = excluded.high,
                low = excluded.low,
                close = excluded.close,
                adj_close = excluded.adj_close,
                volume = excluded.volume,
                fetched_at = excluded.fetched_at
            """,
            [
                (
                    provider,
                    symbol,
                    record["trade_date"],
                    record.get("open"),
                    record.get("high"),
                    record.get("low"),
                    record.get("close"),
                    record.get("adj_close"),
                    record.get("volume"),
                    record["fetched_at"],
                )
                for record in records
            ],
        )


def get_price_coverage(provider: str, symbol: str) -> dict[str, str | int | None]:
    with get_connection() as connection:
        row = connection.execute(
            f"""
            SELECT
                MIN(trade_date) AS min_date,
                MAX(trade_date) AS max_date,
                COUNT(*) AS row_count,
                MAX(fetched_at) AS last_fetched_at
            FROM prices
            WHERE {_USABLE} AND provider = ? AND symbol = ?
            """,
            (provider, symbol),
        ).fetchone()

    with get_connection() as connection:
        state = connection.execute(
            "SELECT * FROM price_series_state WHERE provider=? AND symbol=? AND kind='history'",
            (provider, symbol),
        ).fetchone()
    return {
        "last_attempt_at": state["last_attempt_at"] if state else None,
        "last_attempt_status": state["last_attempt_status"] if state else None,
        "last_success_at": state["last_success_at"] if state else None,
        "price_basis": state["price_basis"] if state else None,
        "last_valid_date": row["max_date"] if row else None,
        "min_date": row["min_date"] if row else None,
        "max_date": row["max_date"] if row else None,
        "row_count": row["row_count"] if row else 0,
        "last_fetched_at": row["last_fetched_at"] if row else None,
    }


def get_earliest_price_date() -> str | None:
    """Data piu' vecchia presente nella cache prezzi (esclusi i cambi stessi).

    Serve al refresh dei cambi: l'analisi converte in euro le serie storiche degli
    strumenti, quindi i tassi devono coprire tutto lo storico dei prezzi, non solo
    il periodo delle operazioni.
    """
    # Serie per serie lungo la chiave primaria (provider, symbol, trade_date): il
    # salto alla serie successiva e il primo prezzo valido di ciascuna sono
    # ricerche nell'indice, non una scansione di tutta la tabella.
    earliest: str | None = None
    with get_connection() as connection:
        series = connection.execute(
            "SELECT provider, symbol FROM prices ORDER BY provider, symbol LIMIT 1"
        ).fetchone()
        while series is not None:
            provider, symbol = series["provider"], series["symbol"]
            if not symbol.upper().endswith("EUR=X"):
                first = connection.execute(
                    f"""
                    SELECT trade_date FROM prices
                    WHERE provider = ? AND symbol = ? AND {_USABLE}
                    ORDER BY trade_date LIMIT 1
                    """,
                    (provider, symbol),
                ).fetchone()
                if first is not None and (earliest is None or first[0] < earliest):
                    earliest = str(first[0])
            series = (
                connection.execute(
                    """
                SELECT provider, symbol FROM prices
                WHERE provider = ? AND symbol > ?
                ORDER BY symbol LIMIT 1
                """,
                    (provider, symbol),
                ).fetchone()
                or connection.execute(
                    """
                SELECT provider, symbol FROM prices
                WHERE provider > ?
                ORDER BY provider, symbol LIMIT 1
                """,
                    (provider,),
                ).fetchone()
            )
    return earliest


def get_prices(
    provider: str,
    symbol: str,
    start_date: date,
    end_date: date,
) -> list[dict[str, str | float | None]]:
    """Serie storica di un periodo, per misurare il rendimento.

    La colonna 'price' espone 'adj_close', cioe' la serie total return con i
    dividendi reinvestiti: e' quella corretta per rendimenti, drawdown e
    correlazioni. Per valorizzare una posizione serve invece get_latest_price.

    I giorni marcati in price_exclusions (spike da errore di download) sono tenuti
    fuori: cosi' saltano da rendimenti, volatilita', drawdown e correlazioni, e i
    giorni adiacenti si ricollegano scavalcando il buco.
    """
    with get_connection() as connection:
        rows = connection.execute(
            f"""
            SELECT
                trade_date AS date,
                open,
                high,
                low,
                close,
                adj_close,
                volume,
                COALESCE(adj_close, close) AS price
            FROM prices
            WHERE {_USABLE} AND provider = ?
              AND symbol = ?
              AND trade_date BETWEEN ? AND ?
              AND NOT EXISTS (
                  SELECT 1 FROM price_exclusions x
                  WHERE x.provider = prices.provider
                    AND x.symbol = prices.symbol
                    AND x.trade_date = prices.trade_date
              )
            ORDER BY trade_date
            """,
            (provider, symbol, start_date.isoformat(), end_date.isoformat()),
        ).fetchall()

    return [dict(row) for row in rows]


def get_price_window(
    provider: str, symbol: str, start_date: date, end_date: date
) -> dict[str, str] | None:
    """Primo e ultimo giorno di get_prices nel periodo, senza leggere la serie.

    Stessi filtri di get_prices (righe utilizzabili, esclusioni dell'utente):
    serve a scegliere fra piu' rotte quella che copre di piu' prima di caricarla.
    """
    with get_connection() as connection:
        row = connection.execute(
            f"""
            SELECT MIN(trade_date) AS first_date, MAX(trade_date) AS last_date
            FROM prices
            WHERE {_USABLE} AND provider = ?
              AND symbol = ?
              AND trade_date BETWEEN ? AND ?
              AND NOT EXISTS (
                  SELECT 1 FROM price_exclusions x
                  WHERE x.provider = prices.provider
                    AND x.symbol = prices.symbol
                    AND x.trade_date = prices.trade_date
              )
            """,
            (provider, symbol, start_date.isoformat(), end_date.isoformat()),
        ).fetchone()
    if row is None or row["first_date"] is None:
        return None
    return {"first_date": row["first_date"], "last_date": row["last_date"]}


def get_series_checked_at(
    provider: str, symbol: str, kind: str = "history"
) -> str | None:
    """Quando l'app ha controllato la serie l'ultima volta, andata a buon fine.

    Un tentativo riuscito, con righe nuove ('success') o senza ('unchanged'),
    conta dal suo inizio; dopo un errore resta l'ultimo successo. Dice se un
    prezzo vecchio e' vecchio perche' la fonte non ha di meglio o perche'
    nessuno l'ha chiesto.
    """
    with get_connection() as connection:
        row = connection.execute(
            "SELECT last_attempt_at, last_attempt_status, last_success_at "
            "FROM price_series_state WHERE provider=? AND symbol=? AND kind=?",
            (provider, symbol, kind),
        ).fetchone()
    if row is None:
        return None
    if (
        row["last_attempt_status"] in {"success", "unchanged"}
        and row["last_attempt_at"]
    ):
        return max(str(row["last_attempt_at"]), str(row["last_success_at"] or ""))
    return row["last_success_at"]


def get_valuation_prices(
    provider: str,
    symbol: str,
    start_date: date,
    end_date: date,
) -> list[dict[str, str | float | None]]:
    """Serie storica dei prezzi, per valorizzare una posizione giorno per giorno.

    Gemella di get_prices, ma espone 'close' e non 'adj_close': vale qui la
    stessa ragione di get_latest_price, cioe' che la serie total return
    incorpora i dividendi reinvestiti e non e' il prezzo dello strumento.
    """
    with get_connection() as connection:
        rows = connection.execute(
            f"""
            SELECT
                trade_date AS date,
                close AS price
            FROM prices
            WHERE {_USABLE} AND provider = ?
              AND symbol = ?
              AND trade_date BETWEEN ? AND ?
              AND close IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM price_exclusions x
                  WHERE x.provider = prices.provider
                    AND x.symbol = prices.symbol
                    AND x.trade_date = prices.trade_date
              )
            ORDER BY trade_date
            """,
            (provider, symbol, start_date.isoformat(), end_date.isoformat()),
        ).fetchall()

    return [dict(row) for row in rows]


def get_latest_price(
    provider: str, symbol: str, until: date | None = None
) -> dict[str, str | float | None] | None:
    """Ultima quotazione nota, per valorizzare una posizione.

    Usa 'close' e non 'adj_close': quest'ultimo e' una serie total return
    (il totalReturn di Morningstar, l'Adj Close di Yahoo) che incorpora i
    dividendi reinvestiti e quindi non e' il prezzo dello strumento.
    Con 'until' e' l'ultima riga di get_valuation_prices fino a quel giorno.
    """
    with get_connection() as connection:
        row = connection.execute(
            f"""
            SELECT
                trade_date,
                close AS price
            FROM prices
            WHERE {_USABLE} AND provider = ?
              AND symbol = ?
              AND trade_date <= ?
              AND close IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM price_exclusions x
                  WHERE x.provider = prices.provider
                    AND x.symbol = prices.symbol
                    AND x.trade_date = prices.trade_date
              )
            ORDER BY trade_date DESC
            LIMIT 1
            """,
            (provider, symbol, (until or date.max).isoformat()),
        ).fetchone()

    return dict(row) if row else None


def upsert_current_quote(provider: str, symbol: str, quote: dict[str, Any]) -> None:
    """Scrive la quotazione corrente di un simbolo, sostituendo la precedente.

    Una riga sola per (provider, symbol): di un prezzo di adesso interessa solo
    l'ultimo, e tenerne la storia vorrebbe dire tenere una seconda serie storica
    accanto a quella vera, con una granularita' che dipende da quante volte si e'
    premuto il pulsante.
    """
    validate_quote(provider, symbol, quote)
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO current_quotes (
                provider, symbol, price, previous_close, change_pct,
                currency, quoted_at, fetched_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(provider, symbol) DO UPDATE SET
                price = excluded.price,
                previous_close = excluded.previous_close,
                change_pct = excluded.change_pct,
                currency = COALESCE(excluded.currency, current_quotes.currency),
                quoted_at = excluded.quoted_at,
                fetched_at = excluded.fetched_at
            """,
            (
                provider,
                symbol,
                quote["price"],
                quote.get("previous_close"),
                quote.get("change_pct"),
                quote.get("currency"),
                quote.get("quoted_at"),
                quote.get("fetched_at") or datetime.now(UTC).isoformat(),
            ),
        )


def get_current_quote(provider: str, symbol: str) -> dict[str, Any] | None:
    """La quotazione corrente in cache, se c'e'. Nessun giudizio sull'eta': quello
    lo da' chi la usa, che sa a cosa gli serve."""
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT price, previous_close, change_pct, currency, quoted_at, fetched_at
            FROM current_quotes
            WHERE provider = ? AND symbol = ?
            """,
            (provider, symbol),
        ).fetchone()

    if row:
        from app.services.price_validation import PriceValidationError

        try:
            validate_quote(provider, symbol, dict(row))
        except PriceValidationError:
            return None
    return dict(row) if row else None


def get_price_points(
    provider: str,
    symbol: str,
    start_date: date,
    end_date: date,
) -> list[dict[str, str | float | bool | None]]:
    """Serie grezza di un periodo, esclusi compresi, con il flag 'excluded'.

    Gemella di get_prices ma senza nascondere i giorni marcati anomali: serve al
    grafico di revisione, dove l'utente deve vedere proprio lo spike e i punti
    gia' esclusi per decidere. 'price' espone close: un rettificato
    isolato non diventa il prezzo dello strumento neppure nella revisione.
    """
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT
                p.trade_date AS date,
                p.open,
                p.high,
                p.low,
                p.close,
                p.adj_close,
                p.volume,
                p.close AS price,
                CASE WHEN x.trade_date IS NULL THEN 0 ELSE 1 END AS excluded,
                x.reason AS exclusion_reason
            FROM prices p
            LEFT JOIN price_exclusions x
              ON x.provider = p.provider
             AND x.symbol = p.symbol
             AND x.trade_date = p.trade_date
            WHERE p.provider = ?
              AND p.symbol = ?
              AND p.trade_date BETWEEN ? AND ?
            ORDER BY p.trade_date
            """,
            (provider, symbol, start_date.isoformat(), end_date.isoformat()),
        ).fetchall()

    points: list[dict[str, str | float | bool | None]] = []
    for row in rows:
        item = dict(row)
        from app.services.price_validation import finite_number

        for key in ("open", "high", "low", "close", "adj_close", "volume", "price"):
            if item.get(key) is not None:
                try:
                    item[key] = finite_number(item[key])
                except (TypeError, ValueError, OverflowError):
                    item[key] = None
        item["excluded"] = bool(item["excluded"])
        points.append(item)
    return points


def add_price_exclusion(
    provider: str,
    symbol: str,
    trade_date: str,
    reason: str | None,
    created_by: str | None,
) -> None:
    """Marca un giorno come anomalo. Idempotente: rimarcare aggiorna solo il motivo."""
    now = datetime.now(UTC).isoformat()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO price_exclusions (
                provider, symbol, trade_date, reason, created_at, created_by
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(provider, symbol, trade_date) DO UPDATE SET
                reason = excluded.reason,
                created_at = excluded.created_at,
                created_by = excluded.created_by
            """,
            (provider, symbol, trade_date, reason, now, created_by),
        )


def remove_price_exclusion(provider: str, symbol: str, trade_date: str) -> bool:
    """Toglie l'esclusione: il prezzo grezzo torna a valere. True se c'era."""
    with get_connection() as connection:
        cursor = connection.execute(
            """
            DELETE FROM price_exclusions
            WHERE provider = ? AND symbol = ? AND trade_date = ?
            """,
            (provider, symbol, trade_date),
        )
        return cursor.rowcount > 0


def get_price_exclusions(provider: str, symbol: str) -> list[dict[str, str | None]]:
    """Le esclusioni attive di una serie, dalla piu' recente."""
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT trade_date, reason, created_at, created_by
            FROM price_exclusions
            WHERE provider = ? AND symbol = ?
            ORDER BY trade_date DESC
            """,
            (provider, symbol),
        ).fetchall()

    return [dict(row) for row in rows]


def get_instrument(provider: str, symbol: str) -> dict[str, str | None] | None:
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT
                provider,
                symbol,
                display_name,
                currency,
                quote_type,
                exchange_name,
                last_synced_at
            FROM instruments
            WHERE provider = ? AND symbol = ?
            """,
            (provider, symbol),
        ).fetchone()

    return dict(row) if row else None
