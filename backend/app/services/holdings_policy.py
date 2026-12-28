"""One policy for scheduler, direct downloads and collective refreshes."""

from app.core.application_warnings import diagnostic_warning


def download_block(card):
    policy = card.get("holdings_download_policy", "enabled")
    if policy == "paused":
        return (
            "holdings_download_paused",
            "Download holdings in pausa. Riprendi i download dalla scheda strumento.",
        )
    if policy == "not_applicable":
        return (
            "holdings_not_applicable",
            "Holdings non previste per scelta sulla scheda. CSV e snapshot locali restano disponibili.",
        )
    return None


def not_applicable_note(card_id):
    return diagnostic_warning(
        "holdings_not_applicable",
        "Holdings non previste per questo strumento: la copertura riflette solo i dati locali disponibili.",
        activity="holdings",
        card_id=card_id,
        entity_type="card",
        entity_id=card_id,
    )
