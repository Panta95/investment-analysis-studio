"""Headers used by downloadable API responses."""


def attachment_headers(filename: str) -> dict[str, str]:
    # Il nome e' gia' ASCII (slug): niente escape RFC 5987 da gestire.
    return {"Content-Disposition": f'attachment; filename="{filename}"'}
