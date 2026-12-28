"""Owned chart transport; bearer tokens never leave this module's calls."""

import json
import re
from datetime import UTC, datetime
from threading import Lock

import requests

from app.services.provider_contract import ProviderFailure, provider_error_code

_lock = Lock()
_last = {"status": "not_tested", "stage": None, "at": None}
URL = "https://www.us-api.morningstar.com/QS-markets/chartservice/v2/timeseries"
CHART_URL = "https://www.morningstar.com/funds/xnas/afozx/chart"


_TOKEN = re.compile(r"[A-Za-z0-9._~+/-]{20,8192}={0,2}")
_NUXT_DATA = re.compile(
    r"""<script\b[^>]*\bid=["']__NUXT_DATA__["'][^>]*>(.*?)</script>""", re.DOTALL
)


def chart_token(session):
    """Parse an explicit token property, not the first occurrence of 'token'.

    The page contains JavaScript variables named token before the actual
    maasToken property. Since November 2026 the property is serialized in the
    Nuxt payload as an index into a flat array ("maasToken":125), so a missing
    literal value falls back to resolving that reference. Ambiguous pages give
    None. Never return or log surrounding HTML.
    """
    response = session.get(CHART_URL, timeout=(15, 90))
    response.raise_for_status()
    for key in ("maasToken", "token", "access_token", "accessToken"):
        pattern = rf"""(?<![\w])['"]?{key}['"]?\s*:\s*['"]({_TOKEN.pattern})['"]"""
        candidates = set(re.findall(pattern, response.text))
        if len(candidates) == 1:
            return candidates.pop()
        if len(candidates) > 1:
            return None
    return _nuxt_payload_token(response.text)


def _nuxt_payload_token(html):
    """Resolve maasToken in the Nuxt payload: objects hold indexes, not values."""
    match = _NUXT_DATA.search(html)
    if match is None:
        return None
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return None
    if not isinstance(data, list):
        return None
    candidates = set()
    for item in data:
        if not isinstance(item, dict) or "maasToken" not in item:
            continue
        ref = item["maasToken"]
        if type(ref) is not int or not 0 <= ref < len(data):
            return None
        value = data[ref]
        if not isinstance(value, str) or not _TOKEN.fullmatch(value):
            return None
        candidates.add(value)
    return candidates.pop() if len(candidates) == 1 else None


def status():
    with _lock:
        return dict(_last)


def _record(result, stage, code=None):
    with _lock:
        _last.update(
            status=result,
            stage=stage,
            error_code=code,
            at=datetime.now(UTC).isoformat(),
        )


def fetch_nav(session, code, start_date, end_date):
    stage = "token"
    try:
        for attempt in range(2):
            stage = "token"
            try:
                token = chart_token(session)
            except requests.HTTPError as exc:
                if (
                    exc.response is not None
                    and exc.response.status_code == 401
                    and attempt == 0
                ):
                    session._init_browser_session()
                    continue
                raise
            # Tokens may be opaque. Reject HTML, whitespace and the dependency's
            # missing-token value without assuming unverified JWT claims.
            valid = isinstance(token, str) and bool(_TOKEN.fullmatch(token))
            if not valid:
                if attempt == 0:
                    session._init_browser_session()
                    continue
                raise ProviderFailure(
                    "Token Morningstar non disponibile: rinnova la sessione e verifica il test prezzi.",
                    code="authentication",
                )
            stage = "prices"
            try:
                response = session.get(
                    URL,
                    params={
                        "query": f"{code}:nav,totalReturn",
                        "frequency": "d",
                        "startDate": start_date.isoformat(),
                        "endDate": end_date.isoformat(),
                        "trackMarketData": "3.6.3",
                        "instid": "DOTCOM",
                    },
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=(15, 90),
                    _refresh_on_waf=False,
                )
            except requests.HTTPError as exc:
                if (
                    exc.response is not None
                    and exc.response.status_code == 401
                    and attempt == 0
                ):
                    session._init_browser_session()
                    continue
                raise
            if response.status_code == 401 and attempt == 0:
                session._init_browser_session()
                continue
            response.raise_for_status()
            raw = response.json()
            if not isinstance(raw, list) or (raw and not isinstance(raw[0], dict)):
                raise ProviderFailure(
                    "Risposta prezzi Morningstar non valida.", code="invalid_data"
                )
            rows = raw[0].get("series", []) if raw else []
            if not isinstance(rows, list):
                raise ProviderFailure(
                    "Serie prezzi Morningstar non valida.", code="invalid_data"
                )
            _record("downloaded" if rows else "empty", stage)
            return rows
    except Exception as exc:
        error_code = provider_error_code(exc)
        _record("failed", stage, error_code)
        messages = {
            "authentication": "Morningstar ha respinto l'accesso ai prezzi anche con la sessione disponibile. Verifica il test prezzi in Diagnostica.",
            "rate_limit": "Morningstar ha limitato le richieste: riprova più tardi.",
            "timeout": "Morningstar non ha risposto entro il tempo previsto.",
            "network": "Collegamento a Morningstar non disponibile.",
        }
        raise ProviderFailure(
            messages.get(error_code, "Acquisizione prezzi Morningstar fallita."),
            code=error_code,
        ) from exc


def mark_validated():
    _record("verified", "validation")


def mark_validation_failed(code="invalid_data"):
    _record("failed", "validation", code)
