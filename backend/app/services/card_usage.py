"""One dependency inventory for catalog badges, previews and deletion guards."""

import json
from collections import Counter, defaultdict
from datetime import timedelta

from app.db.connection import get_connection
from app.db.history import timestamp, utc_now
from app.services.errors import NotFoundError

LABELS = {
    "coupon": "promemoria cedole",
    "tax_scenario": "scenari fiscali",
    "real": "portafogli reali",
    "model": "portafogli modello",
    "benchmark": "benchmark",
    "target": "modelli target",
    "equivalent": "gruppi di strumenti equivalenti",
    "state": "stati del portafoglio",
    "category": "classificazioni",
    "watchlist": "analisi salvate",
    "import": "importazioni",
    "project": "progetti CMA",
    "mapping": "associazioni CMA",
    "history": "azioni annullabili",
    "replacement": "sostituzioni con storico conservato",
    "note": "note personali",
    "preference": "preferenze di listing",
    "run": "risultati CMA conservati",
}
SINGULAR = {
    "real": "portafoglio reale",
    "model": "portafoglio modello",
    "target": "modello target",
    "equivalent": "gruppo di strumenti equivalenti",
    "state": "stato del portafoglio",
    "category": "classificazione",
    "watchlist": "analisi salvata",
    "import": "importazione",
    "project": "progetto CMA",
    "mapping": "associazione CMA",
    "history": "azione annullabile",
    "replacement": "sostituzione con storico conservato",
    "note": "nota personale",
    "preference": "preferenza di listing",
    "run": "risultato CMA conservato",
    "tax_scenario": "scenario fiscale",
}


def refs(value):
    found = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {
                "card_id",
                "cardId",
                "implementation_card_id",
                "benchmark_card_id",
            }:
                if isinstance(item, str) and item:
                    found.add(item)
            elif key == "card_ids" and isinstance(item, list):
                found.update(v for v in item if isinstance(v, str))
            found.update(refs(item))
    elif isinstance(value, list):
        for item in value:
            found.update(refs(item))
    return found


class _Usages(defaultdict):
    """Gli utilizzi di ogni scheda, nell'ordine in cui si leggono."""

    def __init__(self):
        super().__init__(list)

    def add(
        self,
        card,
        owner,
        kind,
        identifier,
        name,
        href=None,
        *,
        removable=True,
        **details,
    ):
        if card:
            self[card].append(
                dict(
                    owner=owner,
                    kind=kind,
                    id=identifier,
                    name=name,
                    href=href,
                    removable=removable,
                    **details,
                )
            )


def _portfolio_href(portfolio):
    if portfolio["kind"] == "real":
        return f"/portfolios/real/{portfolio['id']}"
    return f"/models/{portfolio['id']}"


def inventory():
    result = _Usages()
    with get_connection() as c:
        portfolios = _portfolio_usages(c, result)
        _plan_usages(c, result)
        _analysis_usages(c, result, portfolios)
        _construction_usages(c, result)
        _history_usages(c, result)
    return result


def _portfolio_usages(c, result):
    """Posizioni, operazioni, benchmark, categorie e cedole ignorate."""
    # Ordine di creazione: l'elenco "Utilizzi" resta lo stesso fra un avvio e
    # l'altro. Prima si scorreva un insieme di tuple, il cui ordine dipende dal
    # seme di hash di Python e cambiava a ogni riavvio.
    portfolios = {
        r["id"]: dict(r)
        for r in c.execute("SELECT * FROM portfolios ORDER BY created_at, rowid")
    }
    order = {pid: index for index, pid in enumerate(portfolios)}
    positions = defaultdict(list)
    for row in c.execute("SELECT * FROM portfolio_positions ORDER BY rowid"):
        positions[(row["portfolio_id"], row["card_id"])].append(dict(row))
    transactions = defaultdict(list)
    for row in c.execute("SELECT * FROM portfolio_transactions ORDER BY rowid"):
        transactions[(row["portfolio_id"], row["card_id"])].append(dict(row))
    pairs = sorted(
        positions.keys() | transactions.keys(),
        key=lambda pair: (order[pair[0]], pair[1]),
    )
    for pid, cid in pairs:
        p = portfolios[pid]
        rows, tx = positions[(pid, cid)], transactions[(pid, cid)]
        result.add(
            cid,
            p["user_id"],
            "real" if p["kind"] == "real" else "model",
            pid,
            p["name"],
            _portfolio_href(p),
            removable=not tx,
            positions=rows,
            transaction_count=len(tx),
            closed=bool(tx) and not any((r.get("shares") or 0) > 0 for r in rows),
        )
    for p in portfolios.values():
        result.add(
            p["benchmark_card_id"],
            p["user_id"],
            "benchmark",
            p["id"],
            p["name"],
            _portfolio_href(p),
        )
    for r in c.execute("SELECT * FROM portfolio_categories"):
        p = portfolios[r["portfolio_id"]]
        result.add(
            r["card_id"],
            p["user_id"],
            "category",
            p["id"],
            p["name"],
            _portfolio_href(p),
            category=r["category_id"],
        )
    for r in c.execute("SELECT * FROM coupon_dismissals"):
        p = portfolios[r["portfolio_id"]]
        result.add(
            r["card_id"],
            p["user_id"],
            "coupon",
            r["id"],
            p["name"],
            f"/portfolios/real/{p['id']}",
        )
    return portfolios


def _plan_usages(c, result):
    """Scenari fiscali, target, gruppi di equivalenti e stati del piano."""
    for r in c.execute(
        "SELECT s.*,w.user_id FROM tax_scenarios s JOIN tax_wallets w ON w.id=s.wallet_id"
    ):
        for cid in refs(json.loads(r["inputs_json"])):
            result.add(
                cid,
                r["user_id"],
                "tax_scenario",
                r["id"],
                r["name"],
                "/tax",
                removable=False,
            )
    for r in c.execute("SELECT * FROM target_models"):
        for cid in refs(json.loads(r["categories_json"])) | refs(
            json.loads(r["leveraged_json"])
        ):
            result.add(
                cid,
                r["user_id"],
                "target",
                r["id"],
                r["name"],
                f"/models/targets/{r['id']}",
            )
    # Eliminare la scheda la toglie dal gruppo: il gruppo resta, con gli altri.
    for r in c.execute(
        "SELECT m.card_id, g.id, g.user_id, g.name FROM equivalent_group_members m "
        "JOIN equivalent_groups g ON g.id = m.group_id"
    ):
        result.add(
            r["card_id"],
            r["user_id"],
            "equivalent",
            r["id"],
            r["name"],
            "/models/equivalents",
        )
    for r in c.execute(
        "SELECT r.card_id, s.id, s.user_id, s.as_of FROM portfolio_state_rows r "
        "JOIN portfolio_states s ON s.id = r.state_id"
    ):
        result.add(
            r["card_id"],
            r["user_id"],
            "state",
            r["id"],
            f"Stato al {r['as_of']}",
            "/plan",
            removable=False,
        )


def _analysis_usages(c, result, portfolios):
    """Analisi salvate e bozze di importazione."""
    for r in c.execute("SELECT * FROM watchlists"):
        payload = json.loads(r["payload_json"])
        for cid in refs(payload):
            remaining = [
                v
                for v in payload.get("instruments", [])
                if isinstance(v, dict)
                and v.get("cardId") != cid
                and v.get("card_id") != cid
            ]
            result.add(
                cid,
                r["user_id"],
                "watchlist",
                r["id"],
                r["name"],
                "/analysis",
                removable=bool(remaining or payload.get("portfolioIds")),
            )
    for r in c.execute(
        "SELECT r.*, b.user_id, b.portfolio_id FROM import_rows r JOIN import_batches b ON b.id=r.batch_id"
    ):
        # Original documents are immutable; only explicit draft associations are live references.
        for cid in refs(json.loads(r["overrides_json"])):
            result.add(
                cid,
                r["user_id"],
                "import",
                r["id"],
                portfolios[r["portfolio_id"]]["name"],
                f"/portfolios/real/{r['portfolio_id']}/imports",
            )


def _construction_usages(c, result):
    """Progetti, associazioni e risultati della costruzione CMA."""
    for r in c.execute("SELECT * FROM construction_projects"):
        for cid in refs(json.loads(r["configuration_json"])):
            result.add(
                cid,
                r["user_id"],
                "project",
                r["id"],
                r["name"],
                "/models/construction",
                removable=False,
            )
    for r in c.execute("SELECT id,user_id,card_id FROM construction_mappings"):
        result.add(
            r["card_id"],
            r["user_id"],
            "mapping",
            r["id"],
            "Associazione CMA",
            "/models/construction",
            removable=False,
        )
    for r in c.execute("SELECT id,user_id,snapshot_json FROM construction_runs"):
        for cid in refs(json.loads(r["snapshot_json"])):
            result.add(
                cid,
                r["user_id"],
                "run",
                r["id"],
                "Risultato CMA",
                "/models/construction",
                historical=True,
            )


def _history_usages(c, result):
    """Azioni recenti, sostituzioni attive, note e listing preferiti."""
    cutoff = timestamp(utc_now() - timedelta(days=30))
    for r in c.execute(
        "SELECT id,user_id,label,resources_json FROM history_actions WHERE created_at>?",
        (cutoff,),
    ):
        for cid in refs(json.loads(r["resources_json"])):
            result.add(
                cid, r["user_id"], "history", r["id"], r["label"], removable=False
            )
    for r in c.execute(
        "SELECT id,user_id,source_id,target_id FROM listing_replacements WHERE active=1"
    ):
        for cid in {r["source_id"], r["target_id"]}:
            result.add(
                cid,
                r["user_id"],
                "replacement",
                r["id"],
                "Provenienza della sostituzione",
                removable=False,
            )
    for r in c.execute("SELECT * FROM private_card_notes"):
        result.add(r["card_id"], r["user_id"], "note", r["user_id"], "Nota personale")
    for r in c.execute("SELECT * FROM listing_preferences"):
        result.add(
            r["card_id"], r["user_id"], "preference", r["isin"], "Listing preferito"
        )


def public_usage(card_id, user_id, index=None):
    if index is None:
        with get_connection() as c:
            if not c.execute(
                "SELECT 1 FROM instrument_cards WHERE id=?", (card_id,)
            ).fetchone():
                raise NotFoundError("Scheda strumento non trovata.")
        index = inventory()
    rows = index.get(card_id, [])
    own = [dict(r) for r in rows if r["owner"] == user_id]
    for r in own:
        r.pop("owner")
        if "positions" in r:
            r["positions"] = [
                {**p, "enabled": bool(p["enabled"])} for p in r["positions"]
            ]
    foreign = any(r["owner"] != user_id for r in rows)
    counts = Counter(r["kind"] for r in own if not r.get("historical"))
    summary = (
        " · ".join(
            f"{v} {SINGULAR.get(k, LABELS[k]) if v == 1 else LABELS[k]}"
            for k, v in sorted(counts.items())
        )
        or "Nessun utilizzo corrente personale"
    )
    if foreign:
        summary += " · Usato anche da altri utenti"
    blockers = [f"{LABELS[r['kind']]}: {r['name']}" for r in own if not r["removable"]]
    if foreign:
        blockers.append(
            "La scheda è usata anche da altri utenti; i loro dati restano privati."
        )
    return dict(
        card_id=card_id,
        summary=summary,
        counts=dict(counts),
        uses=own,
        used_elsewhere=foreign,
        can_delete=not blockers,
        blockers=blockers,
    )
