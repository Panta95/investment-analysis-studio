"""Serializza acquisizioni manuali e automatiche della stessa scheda."""

from functools import wraps
from threading import RLock

# Numero limitato di lock anche quando vengono cancellate/ricreate molte schede.
_LOCKS = [RLock() for _ in range(257)]
_SERIES_LOCKS = [RLock() for _ in range(257)]


def card_lock(card_id: str):
    return _LOCKS[hash(card_id) % len(_LOCKS)]


def series_lock(provider: str, symbol: str, kind: str):
    return _SERIES_LOCKS[hash((provider, symbol, kind)) % len(_SERIES_LOCKS)]


def card_operation(*, method: bool = False, activity: str | None = None):
    def decorate(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            card_id = kwargs.get("card_id") or args[1 if method else 0]
            from app.core.diagnostics import diagnostic_scope
            from app.services.download_activity import download_activity

            context = {"activity": activity} if activity else {}

            # Dentro il lock: chi aspetta un'altra acquisizione della stessa
            # scheda non sta ancora scaricando, e la fascia non lo conta.
            with (
                card_lock(str(card_id)),
                diagnostic_scope(
                    card_id=str(card_id),
                    entity_type="card",
                    entity_id=str(card_id),
                    **context,
                ),
            ):
                if activity is None:
                    return function(*args, **kwargs)
                with download_activity.track(activity, card_id=str(card_id)):
                    return function(*args, **kwargs)

        return wrapped

    return decorate
