"""Pure decimal tax replay. No writes, providers, or changes to accounting data."""

import re
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from app.core.application_warnings import diagnostic_warning

ZERO = Decimal(0)
CENT = Decimal("0.01")
STANDARD = Decimal(26)
REDUCED = Decimal("12.5")
#: Quota delle plus e minus su titoli di Stato che entra nello zainetto: il
#: 48,08% fissato dal DL 66/2014, non il rapporto 12,5/26 (48,077%).
GOVERNMENT_WEIGHT = Decimal("0.4808")


def dec(value=0):
    return Decimal(str(value if value is not None else 0))


def money(value):
    return dec(value).quantize(CENT, rounding=ROUND_HALF_UP)


def number(value):
    return float(money(value))


def eur(value):
    return f"{money(value):.2f} €".replace(".", ",")


#: ETC, ETN and ETP are listed like ETFs but are notes, not funds: their gains
#: are redditi diversi and absorb losses. The app files them under "etf".
_NOTE_WRAPPER = re.compile(r"\b(ETC|ETN|ETP)\b", re.IGNORECASE)
#: Notes that do not say so in the name ("WisdomTree Copper", "WisdomTree
#: Physical Bitcoin") are issued from Jersey, the UK or Switzerland, where the
#: UCITS ETFs sold in Italy are not domiciled (they are Irish, Luxembourgish,
#: German, French, Dutch).
_NOTE_DOMICILES = ("GB", "JE", "CH")


def exchange_traded_note(card):
    if any(
        _NOTE_WRAPPER.search(str(card.get(field) or ""))
        for field in ("name", "quote_type")
    ):
        return True
    isin = str(card.get("isin") or "").strip().upper()
    return (
        isin[:2] in _NOTE_DOMICILES
        and "UCITS" not in str(card.get("name") or "").upper()
    )


def default_profile(card):
    kind = card.get("instrument_type")
    if kind == "etf" and exchange_traded_note(card):
        kind = "certificate"
    return {
        "kind": "fund"
        if kind in {"etf", "fund"}
        else "diverse"
        if kind in {"stock", "bond", "certificate"}
        else "unsupported",
        "rate": "12.5"
        if kind == "bond" and card.get("issuer_type") in {"government", "supranational"}
        else "26",
        "government_share": "0",
    }


def effective_rate(profile):
    share = (
        dec(profile.get("government_share")) / 100
        if profile["kind"] == "fund"
        else ZERO
    )
    return dec(profile["rate"]) * (1 - share) + Decimal("12.5") * share


def loss_weight(rate):
    """Share of a result that enters the carry-forward, from its effective rate.

    26% counts in full and 12.5% at 48.08%; a fund's blended rate, set by its
    government-bond share, gets the same blend of the two weights.
    """
    if rate <= 0:
        return ZERO
    government_share = (STANDARD - rate) / (STANDARD - REDUCED)
    return 1 - government_share * (1 - GOVERNMENT_WEIGHT)


def document_tax(row, profile):
    """La fiscalità di un fondo dalla contabile della banca, quando c'è.

    Il LIE è la quota imponibile del provento: la ritenuta è il 26% del
    guadagno per il LIE, e la perdita entra nello zainetto pesata dal LIE (la
    parte in titoli di Stato al 48,08%). Vale per quella sola operazione, al
    posto del profilo della scheda: la quota cambia ogni semestre e conta quella
    del giorno del rimborso. La minus generata dalla banca, se stampata, è la
    minus dello zainetto. Le commissioni di un fondo entrano intere, come nelle
    contabili Fineco; quelle di un ETF pesate come la perdita (XEON).
    """
    values = {"unweighted_fees": row.get("instrument_type") == "fund"}
    share = row.get("taxable_share")
    if profile["kind"] == "fund" and share is not None:
        weight = dec(share) / 100
        values.update(
            rate=STANDARD * weight,
            loss_weight=float(weight),
            taxable_share=float(share),
        )
    loss = row.get("generated_loss")
    if profile["kind"] == "fund" and loss is not None:
        values["document_loss"] = float(loss)
    return values


def resolve_profile(document, day):
    periods = [p for p in document["periods"] if p["start"] <= day]
    period = max(periods, key=lambda p: p["start"]) if periods else None
    unavailable = period is None or bool(document.get("conflicts"))
    provisional = bool(period and period.get("end") and period["end"] < day)
    return {
        "kind": "unsupported" if unavailable else document["kind"],
        "income_kind": document.get("income_kind", "capital"),
        "rate": period["rate"] if period else 26,
        "government_share": period.get("government_share", 0)
        if period and period.get("rate_mode") == "government_share"
        else 0,
        "period_start": period["start"] if period else None,
        "period_end": period.get("end") if period else None,
        "profile_revision": document.get("revision", 0),
        "provisional": provisional,
        "profile_warning": diagnostic_warning(
            "tax_engine.profili_fiscali_discordanti_da_riconciliare.9e8a08",
            "Profili fiscali discordanti da riconciliare.",
        )
        if document.get("conflicts")
        else diagnostic_warning(
            "tax_engine.manca_un_periodo_fiscale_iniziale.cd28b7",
            "Manca un periodo fiscale iniziale valido.",
        )
        if not period
        else diagnostic_warning(
            "tax_engine.periodo_fiscale_mancante_usato_provvisoriamente.c84d69",
            "Periodo fiscale mancante: usato provvisoriamente l'ultimo valore precedente.",
        )
        if provisional
        else None,
    }


def bucket_rows(buckets):
    return [
        {"year": y, "amount": number(v), "expires_on": f"{y + 4}-12-31" if y else None}
        for y, v in sorted(buckets.items(), key=lambda pair: pair[0] or 9999)
        if v > 0
    ]


class LossLedger:
    def __init__(self, buckets=()):
        self.buckets = defaultdict(lambda: ZERO)
        self.expired = []
        for b in buckets:
            self.buckets[b["year"]] += money(b["amount"])

    def expire(self, day):
        for year in sorted(y for y in self.buckets if y is not None):
            if day > f"{year + 4}-12-31" and self.buckets[year] > 0:
                amount = self.buckets[year]
                self.buckets[year] = ZERO
                # The balance right after the expiry: the register shows it as
                # a row of its own, so the balance reads row by row.
                self.expired.append(
                    {
                        "year": year,
                        "amount": number(amount),
                        "expires_on": f"{year + 4}-12-31",
                        "balance_after": number(self.total()),
                    }
                )

    def total(self):
        return sum(self.buckets.values(), ZERO)

    def apply(self, event):
        day = event["fiscal_date"]
        self.expire(day)
        rate = dec(event["rate"])
        diverse = dec(event["diverse_result"])
        capital = max(ZERO, dec(event["capital_result"]))
        # Fees associated with capital income are a separate diverse component.
        # They never reduce the capital-income tax base and, like the fund's own
        # loss, are weighted by its government-bond share, as Fineco does on its
        # money-market ETFs.
        weight = (
            dec(event["loss_weight"])
            if event.get("loss_weight") is not None
            else loss_weight(rate)
        )
        fee_loss = money(
            max(ZERO, dec(event.get("separate_fee_loss")))
            * (1 if event.get("unweighted_fees") else weight)
        )
        normalized = money(diverse * weight)
        used = ZERO
        generated = ZERO
        allocations = []
        if normalized > 0:
            left = normalized
            for year in sorted(self.buckets, key=lambda y: y or 9999):
                take = min(left, self.buckets[year])
                if take > 0:
                    self.buckets[year] -= take
                    left -= take
                    used += take
                    allocations.append({"year": year, "amount": number(take)})
            taxable = left
        else:
            generated = -normalized
            taxable = ZERO
        generated += fee_loss
        components = {"result": max(-normalized, ZERO), "fees": fee_loss}
        if event.get("document_loss") is not None and normalized <= 0:
            # La minus della contabile prevale sul calcolo: la perdita pesata e
            # le commissioni come le ha contate la banca.
            generated = money(event["document_loss"])
            fees = min(fee_loss, generated)
            components = {"result": generated - fees, "fees": fees}
        if generated:
            self.buckets[int(day[:4])] += generated
        # Back from 26%-equivalent to the gain itself, taxed at its own rate: a
        # government-bond gain with no losses to offset pays exactly 12.5%.
        uncompensated = taxable / weight if weight else ZERO
        diverse_tax = money(uncompensated * rate / 100)
        tax = money(uncompensated * rate / 100 + capital * rate / 100)
        return {
            **{
                k: v
                for k, v in event.items()
                if k not in {"diverse_result", "capital_result", "separate_fee_loss"}
            },
            "economic_result": number(event["economic_result"]),
            "fiscal_result": number(diverse + capital),
            "capital_income": number(capital),
            "equivalent_26": number(normalized),
            "used": number(used),
            "generated": number(generated),
            "loss_components": {
                "result": number(components["result"]),
                "fees": number(components["fees"]),
            },
            "taxable_26": number(taxable),
            "uncompensated_gain": number(uncompensated),
            "tax": number(tax),
            "diverse_tax": number(diverse_tax),
            "capital_tax": number(tax - diverse_tax),
            "balance_before": number(self.total() + used - generated),
            "allocations": allocations,
            "balance_after": number(self.total()),
            "rate": float(rate),
        }


def issue_discount_income(row, profile, entry_discount, entry_unknown, warnings):
    """Issue discount accrued while held, from the documents, as capital income.

    It is the discount on the sale or redemption document minus the one on the
    purchases: Fineco's BTP 15GE26, 2.00 at redemption less 1.52 at purchase.
    A redemption prints only the withholding, so the discount is withholding
    over the bond's rate. None when no document of the sale prints a discount.
    """
    if row.get("instrument_type") != "bond":
        return None
    rate = dec(profile.get("rate"))
    if row.get("issue_discount_eur") is not None:
        exit_discount = dec(row["issue_discount_eur"])
    elif row.get("issue_discount_withholding_eur") is not None and rate > 0:
        exit_discount = money(dec(row["issue_discount_withholding_eur"]) * 100 / rate)
    else:
        return None
    if exit_discount <= 0:
        return None
    if entry_unknown:
        warnings.append(
            diagnostic_warning(
                "tax_engine.scarto_di_emissione_senza_acquisto",
                "Scarto di emissione nella contabile, ma l'acquisto non viene da una "
                "contabile importata: indica come reddito di capitale lo scarto "
                "maturato nel possesso, cioè quello della vendita o del rimborso meno "
                "quello dell'acquisto.",
            )
        )
        return None
    income = money(max(ZERO, exit_discount - entry_discount))
    warnings.append(
        diagnostic_warning(
            "tax_engine.scarto_di_emissione_dalle_contabili",
            f"Reddito di capitale di {eur(income)} dallo scarto di emissione "
            f"delle contabili: {eur(exit_discount)} all'uscita meno "
            f"{eur(entry_discount)} all'acquisto. Una rettifica del "
            "reddito di capitale lo sostituisce.",
        )
    )
    return income


def same_day_phase(kind):
    """Order within one day: splits, then purchases, then the rest.

    Fineco calculates purchases before sales on the same day; the economic
    replay follows the same order, so a sale typed before its purchase works.
    """
    return 0 if kind == "split" else 1 if kind in {"buy", "transfer_in"} else 2


def event_order(row):
    return (
        row["fiscal_date"],
        same_day_phase(row["type"]),
        row.get("sequence", 0),
        row.get("created_at", ""),
        row["id"],
    )


def replay_tax(rows):
    """Return events and holdings. Fiscal pools are account + ISIN, never wallet-wide.

    Quantities stay in their historical units; a split changes only the holdings
    of its portfolio. This also avoids applying a split twice across portfolios.
    """
    replay = _TaxReplay()
    for row in sorted(rows, key=event_order):
        replay.apply(row)
    return (
        replay.events,
        replay.holdings,
        replay.pools,
        replay.warnings,
        replay.incomplete,
    )


def _eur_fees(row, fx):
    return dec(row.get("fees")) * (
        1 if row.get("fees_currency", "EUR") == "EUR" else fx
    )


class _TaxReplay:
    """State of the replay. Once incomplete, every later event is incomplete too."""

    def __init__(self):
        self.pools = defaultdict(
            lambda: {
                "quantity": ZERO,
                "cost": ZERO,
                "expenses": ZERO,
                "discount": ZERO,
                "discount_unknown": False,
            }
        )
        self.holdings = {}
        self.events = []
        self.warnings = []
        self.incomplete = False

    def flag(self, warning):
        self.incomplete = True
        self.warnings.append(warning)

    def apply(self, row):
        kind = row["type"]
        # The only place a row's profile is resolved, at its fiscal date; a
        # ready "profile" is accepted for rows built without a document.
        profile = (
            resolve_profile(row["profile_document"], row["fiscal_date"])
            if row.get("profile_document")
            else row["profile"]
        )
        event_warnings = list(row.get("warnings", []))
        if profile.get("profile_warning"):
            event_warnings.append(profile["profile_warning"])
        if (
            profile["kind"] == "unsupported"
            and kind in {"sell", "redemption", "dividend"}
            and row.get("include_tax", True)
        ):
            self.flag(
                diagnostic_warning(
                    "tax_engine.profilo_fiscale_da_classificare_operazione.881143",
                    f"{row.get('card_name', row['card_id'])}: profilo fiscale da classificare; operazione esclusa.",
                )
            )
        currency = str(row.get("currency") or "EUR").upper()
        if kind != "split" and currency != "EUR" and dec(row.get("fx_rate", 1)) == 1:
            # A real exchange rate is never exactly 1: the operation was saved
            # before any rate was available, and costs or proceeds are not in EUR.
            self.flag(
                diagnostic_warning(
                    "tax_engine.cambio_assente_in_valuta",
                    f"{row.get('card_name', row['card_id'])}: operazione in {currency} "
                    "registrata con cambio 1; correggi il cambio dell'operazione.",
                )
            )
        if kind == "dividend":
            self.dividend(row, profile, event_warnings)
            return
        key = (row["portfolio_id"], row["card_id"])
        pool_key = (
            row.get("account_id") or row["portfolio_id"],
            row.get("isin") or row["card_id"],
        )
        pool = self.pools[pool_key]
        holding = self.holdings.setdefault(
            key,
            {"quantity": ZERO, "economic_cost": ZERO, "pool_key": pool_key, "row": row},
        )
        holding["row"] = row
        if kind == "split":
            delta = holding["quantity"] * (dec(row["split_ratio"]) - 1)
            holding["quantity"] += delta
            pool["quantity"] += delta
            return
        quantity = dec(row["quantity"])
        fx = dec(row.get("fx_rate", 1))
        fees = _eur_fees(row, fx)
        factor = Decimal("0.01") if row.get("instrument_type") == "bond" else Decimal(1)
        proceeds = quantity * dec(row["price"]) * factor * fx
        if row.get("quotation_mode") == "dirty":
            proceeds -= dec(row.get("accrued_interest")) * fx
        if kind in {"buy", "transfer_in"}:
            adj = row.get("adjustment", {})
            pool["quantity"] += quantity
            # Keep fees separate, especially for fund capital-income calculations.
            pool["cost"] += (
                dec(adj["fiscal_cost_eur"])
                if adj.get("fiscal_cost_eur") is not None
                else proceeds
            )
            pool["expenses"] += fees
            if row.get("issue_discount_eur") is None:
                pool["discount_unknown"] = True
            else:
                pool["discount"] += dec(row["issue_discount_eur"])
            holding["quantity"] += quantity
            holding["economic_cost"] += proceeds + fees
        elif kind in {"sell", "redemption"}:
            self.sale(row, profile, event_warnings, pool, holding, proceeds, fees)

    def dividend(self, row, profile, event_warnings):
        if not row.get("include_tax", True):
            return
        income_kind = profile.get("income_kind", "capital")
        if profile["kind"] == "unsupported" or income_kind == "unsupported":
            self.flag(
                diagnostic_warning(
                    "tax_engine.classifica_la_natura_fiscale_del.bdaff4",
                    f"{row['card_name']}: classifica la natura fiscale del provento.",
                )
            )
            return
        fx = dec(row.get("fx_rate", 1))
        gross = dec(row.get("amount")) * fx
        fees = _eur_fees(row, fx)
        adj = row.get("adjustment", {})
        fiscal = (
            dec(adj["fiscal_result_eur"])
            if adj.get("fiscal_result_eur") is not None
            else gross
        )
        # Il LIE della contabile vale per un provento di capitale; la minus
        # della banca non c'è sui proventi.
        doc = (
            document_tax(row, profile)
            if income_kind == "capital"
            else {"unweighted_fees": row.get("instrument_type") == "fund"}
        )
        doc.pop("document_loss", None)
        self.events.append(
            {
                **doc,
                "id": row["id"],
                "calculation_incomplete": self.incomplete,
                "portfolio_id": row["portfolio_id"],
                "card_id": row["card_id"],
                "card_name": row.get("card_name", row["card_id"]),
                "isin": row.get("isin"),
                "instrument_type": row.get("instrument_type"),
                "type": "dividend",
                "fiscal_date": row["fiscal_date"],
                "simulated": row.get("simulated", False),
                "sequence": row.get("sequence", 0),
                "date_source": row.get("date_source", "manual"),
                "economic_result": gross - fees,
                "diverse_result": fiscal - fees if income_kind == "diverse" else ZERO,
                "capital_result": fiscal if income_kind == "capital" else ZERO,
                "separate_fee_loss": fees
                if income_kind == "capital" and profile["kind"] == "fund"
                else ZERO,
                "rate": doc.get("rate", effective_rate(profile)),
                "profile": profile,
                "warnings": event_warnings,
                "source": "rettificato"
                if adj.get("fiscal_result_eur") is not None
                else "documento"
                if "taxable_share" in doc
                else "stimato",
            }
        )

    def sale(self, row, profile, event_warnings, pool, holding, proceeds, fees):
        quantity = dec(row["quantity"])
        if (
            quantity > holding["quantity"]
            or quantity > pool["quantity"]
            or pool["quantity"] <= 0
        ):
            self.flag(
                diagnostic_warning(
                    "tax_engine.quantit_non_disponibile_alla_data.45955e",
                    f"{row['id']}: quantità non disponibile alla data fiscale; controlla date e storico.",
                )
            )
            return
        cost = pool["cost"] * quantity / pool["quantity"]
        entry_fees = pool["expenses"] * quantity / pool["quantity"]
        entry_discount = pool["discount"] * quantity / pool["quantity"]
        discount_unknown = pool["discount_unknown"]
        economic_cost = holding["economic_cost"] * quantity / holding["quantity"]
        pool["cost"] -= cost
        pool["expenses"] -= entry_fees
        pool["discount"] -= entry_discount
        pool["quantity"] -= quantity
        if pool["quantity"] == 0:
            pool["discount_unknown"] = False
        holding["quantity"] -= quantity
        holding["economic_cost"] -= economic_cost
        adj = row.get("adjustment", {})
        if adj.get("fiscal_cost_eur") is not None:
            cost = dec(adj["fiscal_cost_eur"])
            # A fund's book cost at the bank excludes fees, which stay a separate
            # loss; for other instruments the explicit cost includes them.
            if profile["kind"] != "fund":
                entry_fees = ZERO
        economic = proceeds - economic_cost - fees
        # An unclassified profile was already flagged, with incomplete, above.
        if not row.get("include_tax", True) or profile["kind"] == "unsupported":
            return
        extra_capital = dec(adj.get("capital_income_eur"))
        document_capital = (
            None
            if adj.get("capital_income_eur") is not None
            or adj.get("fiscal_result_eur") is not None
            else issue_discount_income(
                row, profile, entry_discount, discount_unknown, event_warnings
            )
        )
        if document_capital is not None:
            extra_capital = document_capital
        diverse, capital, separate_fee_loss = _sale_results(
            profile, adj, proceeds, cost, fees, entry_fees, extra_capital
        )
        doc = document_tax(row, profile)
        if adj.get("fiscal_result_eur") is not None:
            # Un risultato rettificato a mano prevale anche sulla minus stampata.
            doc.pop("document_loss", None)
        self.events.append(
            {
                **doc,
                "id": row["id"],
                "calculation_incomplete": self.incomplete,
                "type": row["type"],
                "profile": profile,
                "portfolio_id": row["portfolio_id"],
                "card_id": row["card_id"],
                "card_name": row.get("card_name", row["card_id"]),
                "isin": row.get("isin"),
                "instrument_type": row.get("instrument_type"),
                "fiscal_date": row["fiscal_date"],
                "simulated": row.get("simulated", False),
                "sequence": row.get("sequence", 0),
                "date_source": row.get("date_source", "manual"),
                "economic_result": economic,
                "diverse_result": diverse,
                "capital_result": capital,
                "separate_fee_loss": separate_fee_loss,
                "rate": doc.get("rate", effective_rate(profile)),
                "warnings": event_warnings,
                "source": "rettificato"
                if adj.get("fiscal_result_eur") is not None
                else "documento"
                if document_capital is not None or "taxable_share" in doc
                else "stimato",
            }
        )


def _sale_results(profile, adj, proceeds, cost, fees, entry_fees, extra_capital):
    """Other income (losses included), capital income and the fees a fund keeps
    as a separate loss."""
    fund = profile["kind"] == "fund"
    separate_fee_loss = fees + entry_fees if fund else ZERO
    if adj.get("fiscal_result_eur") is not None:
        fiscal = dec(adj["fiscal_result_eur"])
        # A fund's adjusted result is the price difference only.
        diverse = min(fiscal, ZERO) if fund else fiscal
        capital = max(fiscal, ZERO) if fund else ZERO
    elif fund:
        # As for other instruments, capital income declared on the sale is
        # part of the price difference, not on top of it.
        gross = proceeds - cost - extra_capital
        capital = max(gross, ZERO)
        diverse = min(gross, ZERO)
    else:
        diverse = proceeds - cost - entry_fees - fees - extra_capital
        capital = ZERO
    return diverse, capital + extra_capital, separate_fee_loss


def evaluate(rows, snapshots, as_of, confirmed_zero=False):
    rows = [r for r in rows if r["fiscal_date"] <= as_of]
    events, holdings, pools, warnings, incomplete = replay_tax(rows)
    applicable = [s for s in snapshots if s["as_of"] <= as_of]
    snapshot = max(applicable, key=lambda s: s["as_of"]) if applicable else None
    ledger = LossLedger(snapshot["buckets"] if snapshot else [])
    initialized = snapshot is not None or confirmed_zero
    if not initialized:
        warnings.append(
            diagnostic_warning(
                "tax_engine.inserisci_un_saldo_iniziale_o.6373c0",
                "Inserisci un saldo iniziale o conferma che lo storico parte senza minus pregresse.",
            )
        )
    if ledger.buckets.get(None, ZERO):
        warnings.append(
            diagnostic_warning(
                "tax_engine.una_parte_delle_minus_ha.2504fb",
                "Una rilevazione ha minus senza anno di origine: il calcolo non le fa "
                "mai scadere, quindi il saldo può risultare più alto del vero. Indica "
                "l’anno nella rilevazione: senza, lo zainetto non si può salvare.",
            )
        )
    details = []
    for event in events:
        if (
            snapshot
            and event["fiscal_date"] <= snapshot["as_of"]
            and not event.get("simulated")
        ):
            continue
        details.append(ledger.apply(event))
    ledger.expire(as_of)
    return (
        {
            "as_of": as_of,
            "snapshot_date": snapshot["as_of"] if snapshot else None,
            "initialized": initialized,
            "incomplete": incomplete or not initialized,
            "estimated": True,
            "buckets": bucket_rows(ledger.buckets),
            "balance": number(ledger.total()),
            "potential_tax_saving": number(ledger.total() * STANDARD / 100),
            "expiring_this_year": number(ledger.buckets.get(int(as_of[:4]) - 4, ZERO)),
            "expired": ledger.expired,
            "events": details,
            "warnings": list(dict.fromkeys(warnings)),
            "initial_balance": number(
                sum((dec(b["amount"]) for b in snapshot["buckets"]), ZERO)
            )
            if snapshot
            else 0,
        },
        holdings,
        pools,
    )
