"""Fixed public endpoints; no arbitrary URL fetching or downloads on reads."""

import requests

from app.schemas.factors import FactorMetadata, FactorSeries, SeriesProvider
from app.services.errors import ServiceError
from app.services.network_env import provider_network_env

SOURCE_URLS = {
    "ecb_estr": "https://data-api.ecb.europa.eu/service/data/EST/B.EU000A2QQF08.CI?format=csvdata",
    "french_developed": "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Developed_5_Factors_CSV.zip",
    "french_momentum": "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Developed_Mom_Factor_CSV.zip",
}


FRENCH_RISK_FREE = "french-developed-rf"


def french_model_series(include_momentum: bool) -> list[str]:
    """Le serie del modello French, nell'ordine in cui le usa la regressione."""
    keys = [
        "mkt-rf",
        "smb",
        "hml",
        "rmw",
        "cma",
        *(["wml"] if include_momentum else []),
    ]
    return [f"french-developed-{key}" for key in keys]


def builtin_series() -> list[FactorSeries]:
    estr = FactorMetadata(
        name="BCE · €STR composto",
        kind="risk_free_index",
        frequency="daily",
        unit="index_points",
        currency="EUR",
        hedging="not_applicable",
        source="Banca centrale europea",
        source_url=SOURCE_URLS["ecb_estr"],
        notes="Indice monetario, base 1 ottobre 2019 = 100. Il rendimento si ricava dal rapporto fra livelli alle due date. Nessuna estensione prima del 2019.",
    )
    result = [
        FactorSeries(
            id="ecb-estr",
            provider="ecb_estr",
            metadata=estr,
            stored_unit=estr.stored_unit,
        )
    ]
    for key, label, kind in [
        ("Mkt-RF", "Mercato", "excess_return"),
        ("SMB", "Dimensione", "long_short"),
        ("HML", "Value", "long_short"),
        ("RMW", "Redditività", "long_short"),
        ("CMA", "Investimento", "long_short"),
        ("RF", "Monetario USA", "risk_free_return"),
        ("WML", "Momentum", "long_short"),
    ]:
        provider: SeriesProvider = (
            "french_momentum" if key == "WML" else "french_developed"
        )
        metadata = FactorMetadata(
            name=f"French Developed · {key} · {label}",
            kind=kind,
            frequency="monthly",
            unit="percent",
            currency="USD",
            hedging="not_applicable",
            source="Kenneth R. French Data Library",
            source_url=SOURCE_URLS[provider],
            notes="Rendimenti mensili di ricerca in USD. Conservati in decimali. Mkt-RF è già al netto del riferimento monetario USA; i fattori long-short non sottraggono nuovamente RF. Non convertire uno spread come fosse il prezzo di un ETF. Analisi nella valuta originale, non direttamente contro un portafoglio EUR.",
        )
        result.append(
            FactorSeries(
                id=f"french-developed-{key.lower()}",
                provider=provider,
                metadata=metadata,
                stored_unit="decimal",
            )
        )
    return result


def download_source(provider: str) -> bytes:
    url = SOURCE_URLS.get(provider)
    if url is None:
        raise ServiceError("Fonte non supportata.")
    try:
        with (
            provider_network_env(),
            requests.get(
                url, timeout=(5, 30), stream=True, allow_redirects=False
            ) as response,
        ):
            response.raise_for_status()
            if response.status_code != 200:
                raise ServiceError(
                    "La fonte ha restituito una risposta inattesa. Nessun dato modificato."
                )
            content = bytearray()
            for chunk in response.iter_content(chunk_size=65536):
                content.extend(chunk)
                if len(content) > 4_000_000:
                    raise ServiceError(
                        "La risposta della fonte supera il limite consentito."
                    )
            return bytes(content)
    except requests.RequestException as exc:
        raise ServiceError(
            "Fonte non raggiungibile o download fallito. I dati già salvati restano disponibili; riprova più tardi."
        ) from exc
