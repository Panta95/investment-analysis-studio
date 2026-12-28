"""Browser e sistema di una sessione, riassunti dallo user agent.

Serve solo a riconoscere le proprie sessioni nel profilo ("Firefox su
Windows"): non e' un'identificazione affidabile, lo user agent lo scrive il
client. L'ordine dei controlli conta, perche' quasi tutti i browser si
dichiarano anche Safari e molti anche Chrome.
"""

from __future__ import annotations

import re

_BROWSERS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Edge", re.compile(r"\bEdg(?:e|A|iOS)?/")),
    ("Opera", re.compile(r"\b(?:OPR|Opera)/")),
    ("Samsung Internet", re.compile(r"\bSamsungBrowser/")),
    ("Firefox", re.compile(r"\b(?:Firefox|FxiOS)/")),
    ("Chrome", re.compile(r"\b(?:Chrome|CriOS|HeadlessChrome|Chromium)/")),
    ("Safari", re.compile(r"\bVersion/[\d.]+.*\bSafari/")),
)

_SYSTEMS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("iPhone", re.compile(r"\biPhone\b")),
    ("iPad", re.compile(r"\biPad\b")),
    ("Android", re.compile(r"\bAndroid\b")),
    ("Windows", re.compile(r"\bWindows\b")),
    ("ChromeOS", re.compile(r"\bCrOS\b")),
    ("macOS", re.compile(r"\bMac OS X\b|\bMacintosh\b")),
    ("Linux", re.compile(r"\bLinux\b")),
)


def describe_user_agent(user_agent: str | None) -> str | None:
    """'Firefox su Windows', 'Safari su iPhone'; None se non si riconosce."""
    if not user_agent:
        return None
    browser = next((name for name, rule in _BROWSERS if rule.search(user_agent)), None)
    system = next((name for name, rule in _SYSTEMS if rule.search(user_agent)), None)
    if browser and system:
        return f"{browser} su {system}"
    if browser:
        return browser
    if system:
        return f"Browser su {system}"
    return None
