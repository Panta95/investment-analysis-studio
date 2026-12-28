from pydantic import BaseModel as _PydanticBaseModel
from pydantic import ConfigDict, model_validator


class BaseModel(_PydanticBaseModel):
    """Base comune degli schemi dell'app: NaN e Infinity rifiutati.

    Pydantic di default li accetta nei campi float, e per importi e saldi sono
    veleno: SQLite li salva senza protestare e la serializzazione JSON della
    risposta esplode DOPO il commit, con un 500 a dati ormai scritti. Qui il
    rifiuto avviene alla validazione, come 422, prima di toccare il database.
    """

    model_config = ConfigDict(allow_inf_nan=False)

    @model_validator(mode="after")
    def report_cached_warnings(self):
        from app.core.application_warnings import replay_warnings

        messages = getattr(self, "warnings", None)
        if isinstance(messages, list) and messages:
            fields = {}
            for key, kind in (
                ("card_id", "card"),
                ("portfolio_id", "portfolio"),
                ("account_id", "account"),
            ):
                value = getattr(self, key, None)
                if value:
                    fields = {"entity_type": kind, "entity_id": value}
                    if kind == "card":
                        fields["card_id"] = value
                    break
            replay_warnings(messages, **fields)
        return self
