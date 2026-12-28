"""Risposte HTTP finte e pagine di ricerca dei test su Borsa Italiana."""

from __future__ import annotations


class FakeResponse:
    def __init__(
        self, payload: object = None, status_code: int = 200, text: str = ""
    ) -> None:
        self._payload = payload
        self.status_code = status_code
        self.text = text

    def json(self) -> object:
        if isinstance(self._payload, ValueError):
            raise self._payload
        return self._payload


def search_page(*listings: tuple[str, str]) -> str:
    """La pagina del motore di ricerca, con un link per listing trovato."""
    links = "".join(
        f'<a href="https://www.borsaitaliana.it/borsa/search/scheda.html'
        f'?code={code}&amp;mic={mic}&amp;lang=it">{code}</a>'
        for code, mic in listings
    )
    return f"<html><body>{links}</body></html>"
