"""Small, explicitly synthetic assumptions; no redistributed provider data."""

import base64
from io import BytesIO

from openpyxl import Workbook

NAMES = [
    "Euro Inflation",
    "Euro Cash",
    "Developed World Equity",
    "Euro Government Bonds",
    "Gold",
]
VALUES = [(2, 2.01, 1), (2, 2.02, 1), (5, 6, 16), (3, 3.2, 5), (3, 4, 15)]
CORRELATION = [
    [1, 0, 0, 0, 0],
    [0, 1, 0, 0, 0],
    [0, 0, 1, 0.1, 0.05],
    [0, 0, 0.1, 1, 0.1],
    [0, 0, 0.05, 0.1, 1],
]


def workbook_bytes(mutate=None, percent_cells=False):
    book = Workbook()
    sheet = book.active
    sheet.title = "EUR"
    sheet.append(["2026 estimates and correlations | Euro assumptions"])
    sheet.append(
        [
            "Asset class",
            "Compound Return 2026 (%)",
            "Arithmetic Return 2026 (%)",
            "Annualized Volatility (%)",
            "Compound Return 2025 (%)",
            *NAMES,
        ]
    )
    for i, (name, values) in enumerate(zip(NAMES, VALUES)):
        sheet.append([name, *values, values[0], *CORRELATION[i]])
    if percent_cells:
        for row in sheet.iter_rows(min_row=3, min_col=2, max_col=5):
            for cell in row:
                cell.value /= 100
                cell.number_format = "0.00%"
    if mutate:
        mutate(sheet)
    result = BytesIO()
    book.save(result)
    return result.getvalue()


def import_payload(raw=None, filename="cma.xlsx"):
    return {
        "filename": filename,
        "content_base64": base64.b64encode(raw or workbook_bytes()).decode(),
        "as_of": "2025-09-30",
    }


def pdf_bytes(missing_last=False):
    from _broker_import_support import pdf

    lines = [
        "2026 estimates and correlations | Euro assumptions",
        "Compound return 2025 (%)",
        *NAMES,
        "Annualized volatility (%)",
        "Arithmetic return 2026 (%)",
        "Compound return 2026 (%)",
        "Fixed income",
    ]
    for i, (name, values) in enumerate(zip(NAMES, VALUES)):
        if missing_last and i == len(NAMES) - 1:
            continue
        numbers = [*values, values[0], *CORRELATION[i][: i + 1]]
        lines.append(name + " " + " ".join(f"{n:.2f}" for n in numbers))
    return pdf([(20, 20 + i * 12, line) for i, line in enumerate(lines)])


def config(edition):
    return {
        "edition_id": edition["id"],
        "capital": 10000,
        "years": 10,
        "rebalancing": "yearly",
        "seed": 123,
        "allocations": [
            {
                "id": "a",
                "name": "60/40",
                "kind": "assets",
                "positions": [
                    {"asset_id": "developed-world-equity", "weight_pct": 60},
                    {"asset_id": "euro-government-bonds", "weight_pct": 40},
                ],
            }
        ],
        "scenarios": [{"id": "base", "name": "Originali", "original": True}],
    }
