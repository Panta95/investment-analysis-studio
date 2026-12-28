"""Preview/confirm lifecycle commands. Financial records are never deleted here."""

import hashlib
import json
import math
import secrets
from copy import deepcopy
from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

from app.core.application_warnings import diagnostic_warning
from app.db.connection import get_connection, transaction
from app.db.history import ActionDraft, timestamp, utc_now
from app.db.instrument_cards import (
    delete_instrument_card,
    economic_identity,
    require_instrument_card,
)
from app.schemas.target_models import PLACEHOLDER_IDS
from app.services import listing_state as state
from app.services.card_usage import inventory, public_usage, refs
from app.services.errors import ConflictError, ServiceError
from app.services.history import HistoryService, MutationResult
from app.services.listing_prices import compare, series


def card(identifier):
    result = require_instrument_card(identifier)
    return result


def digest(value):
    return hashlib.sha256(state.encoded(value).encode()).hexdigest()


def listing_identity(value):
    return {
        **economic_identity(value),
        **{
            key: value.get(key)
            for key in (
                "nominal_value",
                "bond_structure",
                "maturity_date",
                "coupon_rate",
                "redemption_price",
            )
        },
    }


def dependencies(user_id, source, target=None):
    return dict(
        state=state.snapshot(user_id),
        guard=state.guard(user_id),
        cards={
            identifier: listing_identity(card(identifier))
            for identifier in (source, target)
            if identifier
        },
        usages=inventory().get(source, []),
    )


def compatibility(a, b):
    from app.services.instrument_search import normalize_isin

    try:
        same = normalize_isin(a.get("isin")) == normalize_isin(b.get("isin"))
    except (ValueError, TypeError):
        same = False
    if a["id"] == b["id"] or not same:
        raise ServiceError("Scegli un listing distinto con lo stesso ISIN valido.")
    if b.get("status") == "archived":
        raise ServiceError(
            "Ripristina la scheda di destinazione prima di usarla per la sostituzione."
        )
    if not a.get("currency") or a.get("currency") != b.get("currency"):
        raise ServiceError("La sostituzione richiede la stessa valuta di negoziazione.")
    for field in (
        "instrument_type",
        "quotation_mode",
        "nominal_value",
        "bond_structure",
        "maturity_date",
        "coupon_rate",
        "redemption_price",
    ):
        if a.get(field) != b.get(field):
            raise ServiceError(f"Convenzioni economiche incompatibili: {field}.")


def _merge_positions(rows, source, target, names):
    output = [r for r in rows if r["card_id"] != source]
    for row in rows:
        if row["card_id"] != source:
            continue
        dest = next(
            (
                r
                for r in output
                if r["portfolio_id"] == row["portfolio_id"] and r["card_id"] == target
            ),
            None,
        )
        if dest:
            name = names.get(row["portfolio_id"], row["portfolio_id"])
            if dest["enabled"] != row["enabled"]:
                raise ServiceError(
                    f"{name}: unione non consentita fra una posizione attiva e una disabilitata."
                )
            if dest.get("category_id") != row.get("category_id"):
                raise ServiceError(
                    f"{name}: sposta gli strumenti nella stessa categoria prima di unire i listing."
                )
            if (dest.get("absolute_weight_pct") is None) != (
                row.get("absolute_weight_pct") is None
            ):
                raise ServiceError(
                    f"{name}: usa lo stesso tipo di peso (relativo o assoluto) prima di unire i listing."
                )
            for key in (
                "shares",
                "weight_pct",
                "relative_weight_pct",
                "absolute_weight_pct",
            ):
                if row.get(key) is not None:
                    dest[key] = (dest.get(key) or 0) + row[key]
                    if not math.isfinite(dest[key]) or (
                        key != "shares" and dest[key] > 100
                    ):
                        raise ServiceError(
                            f"{name}: quantità o pesi risultanti fuori dai limiti; normalizza il modello prima di unire i listing."
                        )
        else:
            output.append({**row, "card_id": target})
    return sorted(output, key=lambda r: r["id"])


def _target_categories(categories, source, target):
    locations = {}

    for node in categories:
        for item in node.get("instruments", []):
            locations[item["card_id"]] = (node["category_id"], item)
    if source in locations and target in locations:
        left, right = locations[source], locations[target]
        if left[0] != right[0] or any(
            left[1].get(key) != right[1].get(key)
            for key in ("tolerance_pp", "tolerance_rel_pct")
        ):
            raise ServiceError(
                "Il modello target usa categorie o tolleranze diverse: correggile prima dell'unione."
            )
        right[1]["weight_pct"] += left[1]["weight_pct"]

        for node in categories:
            node["instruments"] = [
                i for i in node.get("instruments", []) if i["card_id"] != source
            ]
    return state.rewrite(categories, source, target)


def _target_leveraged(items, source, target):
    """La quota a leva dopo la sostituzione: due listing dello stesso strumento
    diventano una voce sola, con la somma dei pesi."""
    merged = []
    for item in items:
        card_id = target if item["card_id"] == source else item["card_id"]
        same = next((m for m in merged if m["card_id"] == card_id), None)
        if same:
            same["weight_pct"] += item["weight_pct"]
        else:
            merged.append({**item, "card_id": card_id})
    return merged


@dataclass
class _Move:
    """Sostituzione del listing a con b nello stato copiato `after`."""

    user_id: str
    before: dict
    after: dict
    a: dict
    b: dict
    now: str

    @property
    def source(self):
        return self.a["id"]

    @property
    def target(self):
        return self.b["id"]

    def portfolio_name(self, portfolio_id):
        return next(
            p["name"] for p in self.before["portfolios"] if p["id"] == portfolio_id
        )


def proposed_state(user_id, before, a, b):
    move = _Move(user_id, before, deepcopy(before), a, b, timestamp(utc_now()))
    source, target, after = move.source, move.target, move.after
    _move_coupon_dismissals(move)
    after["portfolio_positions"] = _merge_positions(
        after["portfolio_positions"],
        source,
        target,
        {p["id"]: p["name"] for p in before["portfolios"]},
    )
    for row in after["portfolio_transactions"]:
        if row["card_id"] == source:
            row["card_id"] = target
    for row in after["portfolios"]:
        if row.get("benchmark_card_id") == source:
            row["benchmark_card_id"] = target
    _move_categories(move)
    _move_equivalents(move)
    affected = {
        r["portfolio_id"]
        for r in before["portfolio_categories"]
        if r["card_id"] == source
    }
    for row in after["portfolio_organization"]:
        if row["portfolio_id"] in affected:
            row["revision"] += 1
    _move_targets(move)
    for row in after["watchlists"]:
        data = json.loads(row["payload_json"])
        if source in refs(data):
            row["payload_json"] = state.encoded(_moved_watchlist(move, data))
            row["updated_at"] = move.now
    for row in after["import_rows"]:
        data = json.loads(row["overrides_json"])
        if source in refs(data):
            row["overrides_json"] = state.encoded(state.rewrite(data, source, target))
            row["version"] += 1
    _move_construction(move)
    notes = after["private_card_notes"]
    for row in list(notes):
        if row["card_id"] == source:
            dest = next((r for r in notes if r["card_id"] == target), None)
            if dest:
                dest["note"] += f"\n\nDal listing {a['name']}:\n{row['note']}"
                notes.remove(row)
            else:
                row["card_id"] = target
    after["listing_preferences"] = [
        r
        for r in after["listing_preferences"]
        if (r["isin"], r["currency"]) != (a["isin"], a["currency"])
    ]
    after["listing_preferences"].append(
        dict(user_id=user_id, isin=a["isin"], currency=a["currency"], card_id=target)
    )
    _accounting_check(before, after, a, b)
    return after


def _move_coupon_dismissals(move):
    dismissals = move.after["coupon_dismissals"]
    for row in list(dismissals):
        if row["card_id"] == move.source:
            if any(
                r["card_id"] == move.target
                and r["portfolio_id"] == row["portfolio_id"]
                and r["coupon_date"] == row["coupon_date"]
                for r in dismissals
            ):
                dismissals.remove(row)
            else:
                row["card_id"] = move.target


def _move_categories(move):
    categories = move.after["portfolio_categories"]
    for row in list(categories):
        if row["card_id"] != move.source:
            continue
        dest = next(
            (
                r
                for r in categories
                if r["portfolio_id"] == row["portfolio_id"]
                and r["card_id"] == move.target
            ),
            None,
        )
        if dest and dest["category_id"] != row["category_id"]:
            name = move.portfolio_name(row["portfolio_id"])
            raise ServiceError(f"{name}: i due listing hanno classificazioni diverse.")
        if dest:
            categories.remove(row)
        else:
            row["card_id"] = move.target


def _move_equivalents(move):
    # Un gruppo di equivalenti segue il listing: se il nuovo e' gia' nello stesso
    # gruppo resta una riga sola; in due gruppi diversi la posizione unita non
    # saprebbe a quale appartenere.
    members = move.after["equivalent_group_members"]
    regrouped = set()
    for row in list(members):
        if row["card_id"] != move.source:
            continue
        dest = next((r for r in members if r["card_id"] == move.target), None)
        if dest and dest["group_id"] != row["group_id"]:
            raise ServiceError(
                "I due listing stanno in gruppi di strumenti equivalenti diversi: "
                "togline uno dal suo gruppo prima della sostituzione."
            )
        if dest:
            members.remove(row)
        else:
            row["card_id"] = move.target
        regrouped.add(row["group_id"])
    for row in move.after["equivalent_groups"]:
        if row["id"] in regrouped:
            row["revision"] += 1
            row["updated_at"] = move.now


def _move_targets(move):
    source, target, after = move.source, move.target, move.after
    for row in after["target_models"]:
        data = json.loads(row["categories_json"])
        leveraged = json.loads(row["leveraged_json"])
        if source in refs(data) | refs(leveraged):
            try:
                row["categories_json"] = state.encoded(
                    _target_categories(data, source, target)
                )
            except ServiceError as exc:
                raise ServiceError(f"{row['name']}: {exc}") from exc
            row["leveraged_json"] = state.encoded(
                _target_leveraged(leveraged, source, target)
            )
            row["revision"] += 1
            row["updated_at"] = move.now
    # L'indice delle schede usate da ogni target: la liquidita' e i titoli di stato
    # sono voci del target, non schede del catalogo, e restano fuori.
    after["target_model_cards"] = [
        dict(model_id=r["id"], card_id=cid)
        for r in after["target_models"]
        for cid in sorted(
            (
                refs(json.loads(r["categories_json"]))
                | refs(json.loads(r["leveraged_json"]))
            )
            - PLACEHOLDER_IDS
        )
    ]


def _moved_watchlist(move, data):
    """Un'analisi salvata sul nuovo listing, senza serie doppie."""
    if not isinstance(data.get("instruments"), list):
        raise ServiceError(
            "Formato dell'analisi salvata non riconosciuto: riaprila e salvala prima della sostituzione."
        )
    # A stored analysis may pin raw provider symbols. Do not silently leave those pointing at the old listing.
    from app.services.price_routing import write_route

    source, target, b = move.source, move.target, move.b
    route = write_route(target, b)

    def remap(value):
        if isinstance(value, list):
            return [remap(v) for v in value]
        if not isinstance(value, dict):
            return value
        replaced = {k: remap(v) for k, v in value.items()}
        replaced = state.rewrite(replaced, source, target)
        if value.get("cardId") == source and route:
            replaced.update(
                symbol=route.symbol,
                provider=route.provider,
                displayName=b["name"],
                itemRange=b.get("morningstar_item_range", 0),
                id=f"{route.provider}:{route.symbol.upper()}",
                secondary=" · ".join(
                    str(b[k]) for k in ("exchange", "currency") if b.get(k)
                ),
            )
        return replaced

    rewritten = remap(data)
    hidden = set(data.get("hiddenKeys", []))
    seen = {}
    items = []
    replacements = {}
    for previous, item in zip(data["instruments"], rewritten["instruments"]):
        key = item.get("id")
        old_key = previous.get("id")
        if old_key and key:
            replacements[old_key] = key
        if key in seen:
            if seen[key] != (old_key in hidden):
                raise ServiceError(
                    "L'analisi salvata contiene una serie visibile e una nascosta da unire: scegli prima lo stesso stato."
                )
            continue
        seen[key] = old_key in hidden
        items.append(item)
    rewritten["instruments"] = items
    rewritten["hiddenKeys"] = list(
        dict.fromkeys(replacements.get(key, key) for key in data.get("hiddenKeys", []))
    )
    return rewritten


def _comparable_mapping(payload):
    return {
        k: v
        for k, v in payload.items()
        if k not in {"notes", "expected_revision", "card_name"}
    }


def _move_construction(move):
    """Mapping editions and completed runs are immutable: a new mapping revision
    goes on the new listing and the projects point to it."""
    source, target, before, after = move.source, move.target, move.before, move.after
    mapping_ids = {}
    for row in sorted(before["construction_mappings"], key=lambda r: r["revision"]):
        if row["card_id"] != source:
            continue
        existing = [
            r
            for r in after["construction_mappings"]
            if r["card_id"] == target and r["edition_id"] == row["edition_id"]
        ]
        payload = state.rewrite(json.loads(row["payload_json"]), source, target)
        payload["card_name"] = move.b["name"]
        original_target = [
            r
            for r in before["construction_mappings"]
            if r["card_id"] == target and r["edition_id"] == row["edition_id"]
        ]
        if original_target and _comparable_mapping(
            json.loads(
                max(original_target, key=lambda r: r["revision"])["payload_json"]
            )
        ) != _comparable_mapping(payload):
            raise ServiceError(
                "Associazioni CMA diverse sul listing di destinazione: riconciliale prima."
            )
        new = {
            **row,
            "id": str(uuid4()),
            "card_id": target,
            "revision": max([r["revision"] for r in existing] or [0]) + 1,
            "payload_json": state.encoded(payload),
            "created_at": move.now,
        }
        after["construction_mappings"].append(new)
        mapping_ids[row["id"]] = new["id"]
    for row in after["construction_projects"]:
        data = json.loads(row["configuration_json"])
        if source not in refs(data):
            continue
        data = state.rewrite(data, source, target)
        for allocation in data.get("allocations", []):
            seen = set()
            for pos in allocation.get("positions", []):
                if pos.get("mapping_id") in mapping_ids:
                    pos["mapping_id"] = mapping_ids[pos["mapping_id"]]
                cid = pos.get("card_id")
                if cid and cid in seen:
                    raise ServiceError(
                        "Il progetto CMA contiene entrambi i listing: unisci prima le allocazioni."
                    )
                seen.add(cid)
        row["configuration_json"] = state.encoded(data)
        row["revision"] += 1
        row["updated_at"] = move.now


def _accounting_check(before, after, a, b):
    from app.services.position_replay import card_metadata, replay

    affected = {
        r["portfolio_id"]
        for r in before["portfolio_transactions"]
        if r["card_id"] == a["id"]
    }
    for pid in affected:
        old = [
            r
            for r in before["portfolio_transactions"]
            if r["portfolio_id"] == pid and r["card_id"] in {a["id"], b["id"]}
        ]
        new = [
            r
            for r in after["portfolio_transactions"]
            if r["id"] in {v["id"] for v in old}
        ]
        if any(r["card_id"] == b["id"] for r in old) and any(
            r["type"] == "split" for r in old
        ):
            raise ServiceError(
                "Unione con split su listing già presenti: riconcilia prima gli eventi."
            )

        def replay_rows(rows):
            return replay(
                [
                    {**r, **card_metadata(a if r["card_id"] == a["id"] else b)}
                    for r in sorted(
                        rows, key=lambda r: (r["trade_date"], r["created_at"], r["id"])
                    )
                ]
            )

        x, y = replay_rows(old), replay_rows(new)
        running = {}
        for left, right in zip(x.steps, y.steps):
            running[left.card_id] = left
            if any(
                abs(sum(getattr(s, k) for s in running.values()) - getattr(right, k))
                > 1e-7
                for k in ("quantity", "cost_basis")
            ):
                raise ServiceError(
                    "L'unione cambierebbe quantità o carico storico degli eseguiti."
                )
        for key in ("realized_pnl", "dividends", "taxes_paid", "accrued_interest"):
            if (
                abs(
                    sum(r[key] for r in x.states.values())
                    - sum(r[key] for r in y.states.values())
                )
                > 1e-7
            ):
                raise ServiceError(
                    "L'unione cambierebbe risultati contabili già registrati."
                )


def _save_preview(user, action, source, target, deps, payload):
    token = secrets.token_urlsafe(32)
    expires = timestamp(utc_now() + timedelta(minutes=10))
    with transaction() as c:
        c.execute(
            "DELETE FROM card_lifecycle_previews WHERE expires_at<?",
            (timestamp(utc_now()),),
        )
        c.execute(
            "INSERT INTO card_lifecycle_previews VALUES (?,?,?,?,?,?,?,?)",
            (
                token,
                user,
                action,
                source,
                target,
                digest(deps),
                state.encoded(payload),
                expires,
            ),
        )
    return token, expires


def _impacts(before, after, a, b, comparison):
    from datetime import date, timedelta

    from app.services.portfolio_history import PortfolioHistoryService
    from app.services.position_replay import card_metadata

    result = []
    end = date.fromisoformat(comparison["effective_date"]) - timedelta(days=1)
    service = PortfolioHistoryService()
    affected = {
        r["portfolio_id"]
        for r in before["portfolio_transactions"]
        if r["card_id"] == a["id"]
    }
    for portfolio in before["portfolios"]:
        if portfolio["id"] not in affected:
            continue

        def points(snapshot, portfolio=portfolio):
            rows = [
                {**r, **card_metadata(card(r["card_id"]))}
                for r in snapshot["portfolio_transactions"]
                if r["portfolio_id"] == portfolio["id"]
            ]
            curve = service._portfolio_curve(rows, None, end)
            values = service._points(curve, rows, end, performance_curve=curve)
            return values[-1] if values and curve.complete else None

        left = points(before)
        right = points(after) if comparison["policy"] == "new_history" else left
        result.append(
            dict(
                portfolio_id=portfolio["id"],
                name=portfolio["name"],
                as_of=end.isoformat(),
                history_preserved=comparison["policy"] == "keep_history",
                before=left.model_dump(mode="json") if left else None,
                after=right.model_dump(mode="json") if right else None,
            )
        )
    return result


def deletion_preview(user_id, source):
    with transaction():
        deps = dependencies(user_id, source)
        usage = public_usage(source, user_id)
        token, expires = _save_preview(user_id, "delete", source, None, deps, {})
    return {
        **usage,
        "preview_token": token,
        "expires_at": expires,
        "warnings": [
            diagnostic_warning(
                "card_lifecycle.i_pesi_salvati_non_saranno.5b912d",
                "I pesi salvati non saranno redistribuiti. La cancellazione definitiva non è annullabile.",
            )
        ],
    }


def replacement_preview(user_id, source, target):
    a, b = card(source), card(target)
    compatibility(a, b)
    # Explicit preview action, never the passive usage endpoint. Downloads have no open DB transaction.
    download_warning = None
    from app.services.instrument_cards import InstrumentCardService

    try:
        InstrumentCardService().refresh_prices(target, force=True)
    except Exception as exc:  # noqa: BLE001 - download fallito: confronto sui dati salvati
        download_warning = diagnostic_warning(
            "card_lifecycle.aggiornamento_del_nuovo_listing_non.710333",
            "Aggiornamento del nuovo listing non riuscito: confronto sui dati già salvati. ",
        ) + str(exc)
    with transaction():
        a, b = card(source), card(target)
        compatibility(a, b)
        deps = dependencies(user_id, source, target)
        old, new = series(a), series(b)
        deps["prices"] = [old, new]
        before = deps["state"]
        required = [
            r["trade_date"]
            for r in before["portfolio_transactions"]
            if r["card_id"] == source
        ]
        report = compare(old, new, required_start=min(required) if required else None)
        conflicts = []
        try:
            after = proposed_state(user_id, before, a, b)
        except ServiceError as exc:
            conflicts.append(str(exc))
            after = None
        uses = public_usage(source, user_id)
        if any(r["kind"] == "tax_scenario" for r in uses["uses"]):
            conflicts.append(
                "La scheda è usata in scenari fiscali salvati: riconcilia gli scenari elencati prima di sostituirla."
            )
        if not any(
            r["kind"] not in {"history", "replacement", "run", "mapping"}
            for r in uses["uses"]
        ):
            conflicts.append("Nessun collegamento personale corrente da trasferire.")
        payload = dict(
            conflicts=conflicts,
            before=before,
            after=after,
            guard=deps["guard"],
            comparison=report,
            prices=[old, new],
            identities={source: a, target: b},
        )
        impacts = _impacts(before, after, a, b, report) if after else []
        token, expires = _save_preview(
            user_id, "replace", source, target, deps, payload
        )
        return dict(
            source_id=source,
            target_id=target,
            usage=uses,
            comparison=report,
            conflicts=conflicts,
            can_confirm=not conflicts,
            warnings=[download_warning] if download_warning else [],
            positions=after["portfolio_positions"] if after else [],
            impacts=impacts,
            preview_token=token,
            expires_at=expires,
        )


def _verified(user_id, source, action, token):
    with get_connection() as c:
        row = c.execute(
            "SELECT * FROM card_lifecycle_previews WHERE token=? AND user_id=? AND source_id=? AND action=?",
            (token, user_id, source, action),
        ).fetchone()
    if row is None or row["expires_at"] <= timestamp(utc_now()):
        raise ConflictError(
            "Anteprima assente o scaduta: controlla nuovamente gli utilizzi.",
            code="card_preview_expired",
        )
    deps = dependencies(user_id, source, row["target_id"])
    if action == "replace":
        deps["prices"] = [series(card(source)), series(card(row["target_id"]))]
    if digest(deps) != row["fingerprint"]:
        raise ConflictError(
            "Utilizzi, schede o prezzi sono cambiati: prepara una nuova anteprima.",
            code="card_preview_changed",
        )
    return dict(row), json.loads(row["payload_json"])


def delete(user_id, source, token):
    with transaction() as c:
        _verified(user_id, source, "delete", token)
        usage = public_usage(source, user_id)
        if not usage["can_delete"]:
            raise ConflictError(
                "La scheda non può essere eliminata: " + "; ".join(usage["blockers"]),
                code="card_in_use",
            )
        snapshot = state.snapshot(user_id)
        group = next(
            (
                r["group_id"]
                for r in snapshot["equivalent_group_members"]
                if r["card_id"] == source
            ),
            None,
        )
        for row in snapshot["target_models"]:
            data = json.loads(row["categories_json"])

            if source in refs(data):
                # Un membro di un gruppo lascia al gruppo la sua voce: il target
                # intendeva la posizione, che resta con gli altri membri.
                cites_group = group in refs(data)
                for node in data:
                    node["instruments"] = [
                        {**i, "card_id": group}
                        if i["card_id"] == source and group and not cites_group
                        else i
                        for i in node.get("instruments", [])
                        if i["card_id"] != source or (group and not cites_group)
                    ]
                c.execute(
                    "UPDATE target_models SET categories_json=?,revision=revision+1 WHERE id=?",
                    (state.encoded(data), row["id"]),
                )
                c.execute(
                    "DELETE FROM target_model_cards WHERE model_id=? AND card_id=?",
                    (row["id"], source),
                )
                if group and not cites_group:
                    c.execute(
                        "INSERT INTO target_model_groups (model_id, group_id) VALUES (?, ?)",
                        (row["id"], group),
                    )
        for row in state.snapshot(user_id)["watchlists"]:

            def detach(value):
                if isinstance(value, list):
                    return [
                        detach(v)
                        for v in value
                        if not (
                            isinstance(v, dict)
                            and (
                                v.get("cardId") == source or v.get("card_id") == source
                            )
                        )
                    ]
                if isinstance(value, dict):
                    return {
                        k: (
                            [v for v in item if v != source]
                            if k == "card_ids"
                            else detach(item)
                        )
                        for k, item in value.items()
                    }
                return value

            c.execute(
                "UPDATE watchlists SET payload_json=? WHERE id=?",
                (state.encoded(detach(json.loads(row["payload_json"]))), row["id"]),
            )
        for row in state.snapshot(user_id)["import_rows"]:
            data = json.loads(row["overrides_json"])
            if data.get("card_id") == source:
                data["card_id"] = ""
                c.execute(
                    "UPDATE import_rows SET overrides_json=?,version=version+1 WHERE id=?",
                    (state.encoded(data), row["id"]),
                )
        c.execute(
            "DELETE FROM listing_preferences WHERE user_id=? AND card_id=?",
            (user_id, source),
        )
        delete_instrument_card(source)
        from app.services.history import record_external_change

        record_external_change(user_id)


def replace(user_id, source, token, key, revision=None):
    def mutate():
        row, payload = _verified(user_id, source, "replace", token)
        if payload["after"] is None or payload.get("conflicts"):
            raise ServiceError("La sostituzione presenta conflitti: correggili prima.")
        target = row["target_id"]
        compatibility(card(source), card(target))
        state.restore(payload["before"], payload["after"])
        from app.services.real_portfolios import RealPortfolioService

        affected = {
            r["portfolio_id"]
            for r in payload["before"]["portfolio_transactions"]
            if r["card_id"] == source
        }
        for p in payload["before"]["portfolios"]:
            if p["id"] in affected:
                RealPortfolioService().rebuild_positions(user_id, p)
        after = state.snapshot(user_id)
        identifier = str(uuid4())
        with get_connection() as c:
            c.execute(
                "INSERT INTO listing_replacements VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    identifier,
                    user_id,
                    source,
                    target,
                    timestamp(utc_now()),
                    payload["comparison"]["effective_date"],
                    1,
                    payload["comparison"]["policy"],
                    state.encoded(payload["before"]),
                    state.encoded(after),
                    state.encoded(payload["prices"]),
                    state.encoded(payload["identities"]),
                ),
            )
        return MutationResult(
            dict(id=identifier, source_id=source, target_id=target),
            action=ActionDraft(
                kind="listing_replacement",
                operation="update",
                label=f"Sostituzione listing · {card(source)['name']}",
                before={"id": identifier, "active": False},
                after={"id": identifier, "active": True},
                dependencies={
                    "cards": {i: listing_identity(card(i)) for i in (source, target)},
                    "guard": payload["guard"],
                },
                resources={
                    "card_ids": [source, target],
                    "portfolio_ids": [p["id"] for p in after["portfolios"]],
                },
            ),
        )

    return HistoryService().run_mutation(
        user_id,
        method="POST",
        path=f"/api/cards/{source}/replacement",
        body={"preview_token": token},
        authorize=lambda: HistoryService.authorize_mutation(user_id),
        mutate=mutate,
        idempotency_key=key,
        expected_revision=revision,
    )


class ListingReplacementHandler:
    def _row(self, user_id, action):
        identifier = json.loads(action["after_json"])["id"]
        with get_connection() as c:
            row = c.execute(
                "SELECT * FROM listing_replacements WHERE id=? AND user_id=?",
                (identifier, user_id),
            ).fetchone()
        if row is None:
            raise ConflictError(
                "Registrazione della sostituzione non disponibile.",
                code="history_dependency_conflict",
            )
        return dict(row)

    def check(self, user_id, action, direction):
        row = self._row(user_id, action)
        deps = json.loads(action["dependencies_json"])
        expected = json.loads(
            row["after_json" if direction == "undo" else "before_json"]
        )
        if (
            state.comparable(state.snapshot(user_id)) != state.comparable(expected)
            or state.guard(user_id) != deps["guard"]
            or bool(row["active"]) != (direction == "undo")
        ):
            raise ConflictError(
                "I collegamenti sono cambiati dopo la sostituzione.",
                code="history_state_conflict",
            )
        if any(
            listing_identity(card(cid)) != identity
            for cid, identity in deps["cards"].items()
        ):
            raise ConflictError(
                "L'identità di un listing è cambiata.",
                code="history_dependency_conflict",
            )

    def apply(self, user_id, action, direction):
        row = self._row(user_id, action)
        before, after = json.loads(row["before_json"]), json.loads(row["after_json"])
        state.restore(
            state.snapshot(user_id),
            before if direction == "undo" else after,
        )
        with get_connection() as c:
            c.execute(
                "UPDATE listing_replacements SET active=? WHERE id=?",
                (int(direction == "redo"), row["id"]),
            )
