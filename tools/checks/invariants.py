r"""I conti tornano fra loro? Verifiche sul dato vero, via API.

I test unitari girano su fixture pulite, e le fixture pulite mentono: comprano al prezzo
di chiusura, senza commissioni, in giorni di borsa aperta. Il bug degli 8,50 euro
comparsi dal nulla nel contributo mensile passava tutti i test proprio per questo, e lo
ha trovato una verifica come queste, sui dati veri della sandbox.

Ogni verifica qui dentro chiede una cosa sola: **la stessa grandezza, calcolata in due
modi diversi, viene uguale?** L'additivita' non e' un vezzo, e' cio' che rende una misura
una misura: se la somma dei contributi non fa il risultato del portafoglio, uno dei due
numeri e' sbagliato -- e non sappiamo quale.

Uso rapido (PowerShell), senza sandbox ne' rete -- istanza usa-e-getta sul
database di prova committato (tools/checks/fixture/):

    .\tools\checks\run-invariants.ps1

Oppure a mano, contro una sandbox avviata e popolata:

    backend\.venv\Scripts\python.exe tools\checks\invariants.py

Variabili d'ambiente:
    SANDBOX_URL   default http://127.0.0.1:8001
    SANDBOX_USER  default claude
    SANDBOX_PASS  default Sandbox!2026claude

Esce con codice 1 se un invariante non regge: e' pensato per essere lanciato
prima di un commit che tocca i calcoli.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Iterator
from datetime import date
from typing import Any

import requests

BASE = os.getenv("SANDBOX_URL", "http://127.0.0.1:8001") + "/api"
USER = os.getenv("SANDBOX_USER", "claude")
PASS = os.getenv("SANDBOX_PASS", "Sandbox!2026claude")

# Gli importi sono arrotondati al centesimo prima di essere sommati: un errore piu'
# piccolo di mezzo centesimo e' l'arrotondamento, non un difetto.
TOLERANCE = 0.011

session = requests.Session()


class Skip(Exception):
    """Manca il dato per fare la verifica: non e' un fallimento, e' un'astensione."""


def call(method: str, path: str, **kw: Any) -> Any:
    response = session.request(method, BASE + path, timeout=120, **kw)
    if response.status_code >= 400:
        raise AssertionError(
            f"{method} {path} -> {response.status_code}: {response.text[:200]}"
        )
    return response.json() if response.text else None


def close(a: float, b: float) -> bool:
    return abs(a - b) <= TOLERANCE


class Context:
    """Cio' che c'e' nella app: si legge una volta sola, poi lo usano tutte le verifiche."""

    def __init__(self) -> None:
        portfolios = call("GET", "/portfolios?limit=100")["results"]
        self.real = [p for p in portfolios if p["kind"] == "real"]
        self.models = [
            p
            for p in portfolios
            if p["kind"] != "real" and p["allocation_mode"] == "weight"
        ]
        self.cards_with_holdings = [
            c
            for c in call("GET", "/cards?limit=200")["results"]
            if c.get("snapshot_count")
        ]

    def first_real(self) -> dict[str, Any]:
        if not self.real:
            raise Skip("nessun portafoglio reale")
        return self.real[0]

    def first_model(self) -> dict[str, Any]:
        """Il modello che il portafoglio insegue davvero, se ne insegue uno.

        Un modello a caso puo' non avere un solo titolo in comune col portafoglio:
        quello salvato sul portafoglio e' il confronto sensato.
        """
        if not self.models:
            raise Skip("nessun modello a pesi")
        followed = self.first_real().get("model_portfolio_id")
        for model in self.models:
            if model["id"] == followed:
                return model
        return self.models[0]

    def followed_real(self) -> dict[str, Any]:
        """Il primo portafoglio reale che insegue un modello.

        Scostamento e piano di ingresso misurano la distanza dal modello associato al
        portafoglio, lo stesso del confronto dei pesi: senza, non c'e' niente da
        verificare.
        """
        for portfolio in self.real:
            if portfolio.get("model_portfolio_id") or portfolio.get("target_model_id"):
                return portfolio
        raise Skip("nessun portafoglio reale con un modello associato")


# --- Le verifiche ---------------------------------------------------------------
#
# Ognuna riceve il contesto e restituisce una riga di dettaglio (cio' che ha misurato).
# Se qualcosa non torna solleva AssertionError; se manca il dato, Skip.


def attribution_is_additive(ctx: Context) -> str:
    """Il risultato del portafoglio e' la somma dei risultati delle posizioni.

    E ogni posizione e' la somma esatta delle sue tre voci. Se non tornasse, le quote
    percentuali mostrate accanto (share_pct) sarebbero quote di niente.
    """
    portfolio = ctx.first_real()
    result = call("GET", f"/portfolios/{portfolio['id']}/attribution")

    from_positions = round(sum(p["total_pnl"] for p in result["positions"]), 2)
    if not close(from_positions, result["total_pnl"]):
        raise AssertionError(
            f"le posizioni sommano {from_positions:.2f}, il portafoglio dice {result['total_pnl']:.2f}"
        )

    for position in result["positions"]:
        parts = round(
            position["unrealized_pnl"]
            + position["realized_pnl"]
            + position["dividends"],
            2,
        )
        if not close(parts, position["total_pnl"]):
            raise AssertionError(
                f"{position['card_name']}: le tre voci sommano {parts:.2f}, "
                f"il totale dice {position['total_pnl']:.2f}"
            )
    return f"{len(result['positions'])} posizioni, totale {result['total_pnl']:.2f} EUR"


def contribution_is_additive_twice(ctx: Context) -> str:
    """I mesi sommano al periodo, e dentro ogni mese le posizioni sommano al mese.

    E' l'invariante che si e' rotto per davvero: ancorando il primo periodo al giorno
    del primo acquisto, il costo di quell'acquisto cadeva fuori dall'intervallo e
    comparivano 8,50 euro dal nulla.
    """
    portfolio = ctx.first_real()
    result = call("GET", f"/portfolios/{portfolio['id']}/contribution")
    if not result["periods"]:
        raise Skip("nessun periodo (portafoglio senza operazioni)")

    from_periods = round(sum(period["total_pnl"] for period in result["periods"]), 2)
    if not close(from_periods, result["total_pnl"]):
        raise AssertionError(
            f"i mesi sommano {from_periods:.2f}, il totale dice {result['total_pnl']:.2f}"
        )

    for period in result["periods"]:
        from_positions = round(sum(p["pnl"] for p in period["positions"]), 2)
        if not close(from_positions, period["total_pnl"]):
            raise AssertionError(
                f"{period['label']}: le posizioni sommano {from_positions:.2f}, "
                f"il mese dice {period['total_pnl']:.2f}"
            )

    last = result["periods"][-1]
    if not close(last["cumulative_pnl"], result["total_pnl"]):
        raise AssertionError(
            f"il cumulato dell'ultimo mese e' {last['cumulative_pnl']:.2f}, "
            f"il totale dice {result['total_pnl']:.2f}"
        )
    return f"{len(result['periods'])} mesi, totale {result['total_pnl']:.2f} EUR"


def contribution_agrees_with_attribution(ctx: Context) -> str:
    """Chi ha fatto il risultato e quando: due strade, stesso risultato.

    Sono due calcoli indipendenti (uno per posizione sulle operazioni, uno per intervalli
    mensili sui controvalori). Devono arrivare allo stesso numero, posizione per
    posizione: se divergono, uno dei due pannelli sta mentendo, e a schermo sembrano
    entrambi credibili.
    """
    portfolio = ctx.first_real()
    attribution = call("GET", f"/portfolios/{portfolio['id']}/attribution")
    contribution = call("GET", f"/portfolios/{portfolio['id']}/contribution")
    if not contribution["periods"]:
        raise Skip("nessun periodo")

    if not close(attribution["total_pnl"], contribution["total_pnl"]):
        raise AssertionError(
            f"attribuzione {attribution['total_pnl']:.2f} contro "
            f"contributo {contribution['total_pnl']:.2f}"
        )

    by_card: dict[str, float] = {}
    for period in contribution["periods"]:
        for position in period["positions"]:
            by_card[position["card_id"]] = round(
                by_card.get(position["card_id"], 0.0) + position["pnl"], 2
            )
    for position in attribution["positions"]:
        expected = by_card.get(position["card_id"], 0.0)
        if not close(expected, position["total_pnl"]):
            raise AssertionError(
                f"{position['card_name']}: attribuzione {position['total_pnl']:.2f}, "
                f"contributo {expected:.2f}"
            )
    return f"{attribution['total_pnl']:.2f} EUR per entrambe le strade"


def _crypto_in(wealth: dict[str, Any]) -> float:
    """Il blocco cripto, quando entra nel totale; zero per chi non le ha."""
    crypto = wealth.get("crypto")
    return float(crypto["total_eur"]) if crypto and crypto["included"] else 0.0


def wealth_adds_up(ctx: Context) -> str:
    """Il patrimonio e' investimenti piu' liquidita' piu' cripto. Nient'altro."""
    wealth = call("GET", "/wealth/overview")
    parts = round(
        wealth["portfolios_total_value"]
        + wealth["accounts_total_balance"]
        + _crypto_in(wealth),
        2,
    )
    if not close(parts, wealth["total_wealth"]):
        raise AssertionError(
            f"investimenti + liquidita' + cripto = {parts:.2f}, "
            f"il totale dice {wealth['total_wealth']:.2f}"
        )
    return f"{wealth['total_wealth']:.2f} EUR"


def the_wealth_curve_ends_where_the_overview_says(ctx: Context) -> str:
    """L'ultimo punto della curva del patrimonio e' il patrimonio di oggi.

    La curva ricostruisce giorno per giorno posizioni e saldi (prezzi riportati
    avanti, movimenti cumulati); la panoramica somma le posizioni all'ultimo
    prezzo e i saldi correnti. Due strade indipendenti che devono finire nello
    stesso presente: se divergono, una delle due viste racconta un patrimonio
    che non esiste.
    """
    overview = call("GET", "/wealth/overview")
    history = call("GET", "/wealth/history")
    if not history["points"]:
        raise Skip("curva del patrimonio vuota")
    if not history.get("value_complete", True):
        raise Skip("curva parziale: una posizione non e' prezzabile")
    last = history["points"][-1]
    # Le cripto sono una fascia a parte sopra la curva: il totale di oggi e'
    # la curva piu' la fascia.
    end = last["value_eur"] + (last.get("crypto_eur") or 0)
    if not close(end, overview["total_wealth"]):
        raise AssertionError(
            f"la curva finisce a {end:.2f} ({last['date']}), "
            f"la panoramica dice {overview['total_wealth']:.2f}"
        )
    return f"{end:.2f} EUR al {last['date']}, come la panoramica"


def the_crypto_block_is_all_that_the_crypto_add(ctx: Context) -> str:
    """Il Patrimonio con le cripto e' quello senza piu' il blocco «Cripto».

    Spegnere le cripto non deve toccare niente altro: ne' i portafogli ne' la
    liquidita'. Chi non le ha abilitate riceve lo stesso Patrimonio nei due casi.
    """
    with_crypto = call("GET", "/wealth/overview?include_crypto=true")
    without = call("GET", "/wealth/overview?include_crypto=false")
    block = with_crypto.get("crypto")
    added = float(block["total_eur"]) if block else 0.0
    if not close(without["total_wealth"] + added, with_crypto["total_wealth"]):
        raise AssertionError(
            f"senza cripto {without['total_wealth']:.2f} + blocco {added:.2f}, "
            f"con le cripto {with_crypto['total_wealth']:.2f}"
        )
    for key in ("portfolios_total_value", "accounts_total_balance"):
        if not close(with_crypto[key], without[key]):
            raise AssertionError(f"{key} cambia con le cripto")
    if block is None:
        return (
            f"nessuna cripto: {with_crypto['total_wealth']:.2f} EUR in entrambi i casi"
        )
    return f"{without['total_wealth']:.2f} + {added:.2f} = {with_crypto['total_wealth']:.2f} EUR"


#: Le rotte della sezione in lettura: chi non ha le cripto riceve 403 da tutte.
CRYPTO_ROUTES = (
    "/crypto/overview",
    "/crypto/history",
    "/crypto/assets",
    "/crypto/assets/search?q=bitcoin",
    "/crypto/venues",
    "/crypto/checks",
)


def _crypto_enabled() -> bool:
    return bool(call("GET", "/auth/session")["user"].get("crypto_enabled"))


def the_crypto_curve_ends_where_the_crypto_overview_says(ctx: Context) -> str:
    """L'ultimo punto dell'andamento delle cripto e' il valore della loro Panoramica.

    Due strade: la curva rigioca le fotografie giorno per giorno, la Panoramica
    prende l'ultima di ogni saldo. Per chi non ha le cripto non c'e' ne' l'una
    ne' l'altra: tutte e due rispondono 403.
    """
    if not _crypto_enabled():
        codes = {
            session.get(BASE + path, timeout=60).status_code
            for path in ("/crypto/history", "/crypto/overview")
        }
        if codes != {403}:
            raise AssertionError(f"sezione spenta, ma le rotte rispondono {codes}")
        return "sezione spenta: andamento e panoramica rispondono 403"
    history = call("GET", "/crypto/history")
    overview = call("GET", "/crypto/overview")
    if not history["points"]:
        raise Skip("nessuna fotografia dei saldi")
    # La curva arriva sempre a oggi (UTC), con il prezzo della Panoramica.
    last = history["points"][-1]
    if not close(last["value_eur"], overview["total_eur"]):
        raise AssertionError(
            f"la curva finisce a {last['value_eur']:.2f}, "
            f"la panoramica dice {overview['total_eur']:.2f}"
        )
    return f"{last['value_eur']:.2f} EUR al {last['date']}, come la panoramica"


def the_crypto_groups_add_up_to_the_total(ctx: Context) -> str:
    """Raggruppare per sottostante non cambia il totale delle cripto.

    Ogni asset sta in un solo gruppo (il suo o quello della moneta base): la
    somma dei gruppi e' il totale della Panoramica, e i gruppi coprono tutte
    le righe per asset.
    """
    if not _crypto_enabled():
        code = session.get(BASE + "/crypto/overview", timeout=60).status_code
        if code != 403:
            raise AssertionError(f"sezione spenta, ma la panoramica risponde {code}")
        return "sezione spenta: la panoramica risponde 403, nessun gruppo"
    overview = call("GET", "/crypto/overview")
    groups = overview["groups"]
    listed = sorted(i for g in groups for i in g["asset_ids"])
    assets = sorted(row["asset"]["id"] for row in overview["assets"])
    if listed != assets:
        raise AssertionError(f"{len(listed)} asset nei gruppi, {len(assets)} righe")
    summed = sum(g["value_eur"] or 0 for g in groups)
    if not close(summed, overview["total_eur"]):
        raise AssertionError(
            f"i gruppi sommano {summed:.2f}, il totale e' {overview['total_eur']:.2f}"
        )
    return f"{len(groups)} gruppi per {len(assets)} asset, {summed:.2f} EUR"


def crypto_stay_hidden_from_who_does_not_use_them(ctx: Context) -> str:
    """Senza l'interruttore: 403 da ogni rotta della sezione, niente nel Patrimonio."""
    if _crypto_enabled():
        raise Skip("cripto abilitate per questo utente")
    opened = [
        path
        for path in CRYPTO_ROUTES
        if session.get(BASE + path, timeout=60).status_code != 403
    ]
    if opened:
        raise AssertionError(f"rotte aperte senza interruttore: {opened}")
    if call("GET", "/wealth/overview").get("crypto") is not None:
        raise AssertionError("il Patrimonio porta il blocco cripto")
    points = call("GET", "/wealth/history")["points"]
    if any(point.get("crypto_eur") is not None for point in points):
        raise AssertionError("lo storico del Patrimonio porta le cripto")
    return f"{len(CRYPTO_ROUTES)} rotte a 403, nessun campo cripto nel Patrimonio"


def every_aggregate_agrees_on_the_twr(ctx: Context) -> str:
    """L'unione di un solo portafoglio deve avere il TWR di quel portafoglio.

    Patrimonio, gruppi e vista per conto misurano il TWR sul "portafoglio
    unione": fusione delle curve dei membri, operazioni di tutti come flussi
    esterni. E' un percorso di calcolo diverso da quello del singolo
    portafoglio -- ed e' proprio per questo che, quando l'unione contiene UN
    portafoglio solo, i due percorsi misurano la stessa identica cosa e devono
    dare lo stesso numero. Se divergono, uno dei due indici e' inventato, e il
    benchmark mostrato accanto confronta contro il niente.
    """
    portfolio = ctx.first_real()
    own = call("GET", f"/portfolios/{portfolio['id']}/history")
    if own.get("twr_pct") is None:
        raise Skip("il portafoglio non ha un TWR (curva vuota o parziale)")

    # Gli aggregati che contengono esattamente questo portafoglio, e nient'altro.
    aggregates: list[tuple[str, str]] = []
    for group in call("GET", "/portfolio-groups")["results"]:
        if group["member_ids"] == [portfolio["id"]]:
            aggregates.append(
                (
                    f"gruppo '{group['name']}'",
                    f"/portfolio-groups/{group['id']}/history",
                )
            )
            break
    account_id = portfolio.get("account_id")
    only_one_on_account = (
        sum(1 for p in ctx.real if p.get("account_id") == account_id) == 1
    )
    if account_id and only_one_on_account:
        aggregates.append(("vista per conto", f"/accounts/{account_id}/history"))
    if len(ctx.real) == 1:
        aggregates.append(("patrimonio", "/wealth/history"))
    if not aggregates:
        raise Skip("nessun aggregato contiene esattamente questo portafoglio")

    for name, path in aggregates:
        result = call("GET", path)
        for field, label in (("twr_pct", "TWR"), ("max_drawdown_pct", "drawdown")):
            expected = own.get(field)
            found = result.get(field)
            if expected is None:
                continue
            if found is None or not close(found, expected):
                raise AssertionError(
                    f"{name}: {label} {found}, il portafoglio da solo dice {expected}"
                )
    checked = ", ".join(name for name, _ in aggregates)
    return f"TWR {own['twr_pct']:.2f}% e drawdown identici su: {checked}"


def a_full_rebalance_is_zero_sum(ctx: Context) -> str:
    """Senza versamento, riallineare non crea denaro: cio' che si compra si vende.

    Se la liquidita' del conto e' una riga del portafoglio, la somma zero comprende
    anche lei: cio' che gli eseguiti spendono, commissioni incluse, esce dal conto.
    """
    portfolio = ctx.followed_real()
    plan = call(
        "GET",
        f"/portfolios/{portfolio['id']}/rebalance",
        params={"contribution": 0, "mode": "full"},
    )
    if plan.get("cash_included"):
        spent = sum(
            row["effective_value"] + row["commission"]
            for row in plan["rows"]
            if not row.get("is_cash")
        )
        moved = plan["cash_value"] - plan["cash_after"]
        if not close(spent, moved):
            raise AssertionError(
                f"gli eseguiti spendono {spent:.2f}, ma la liquidita' scende di {moved:.2f}"
            )
        return f"eseguiti per {spent:.2f} EUR, tutti presi dalla liquidita' del conto"
    net = round(plan["total_buy"] + plan["total_sell"], 2)
    if not close(net, 0.0):
        raise AssertionError(
            f"compra {plan['total_buy']:.2f}, vende {plan['total_sell']:.2f}, netto {net:.2f}"
        )
    return f"compra e vende {plan['total_buy']:.2f} EUR, netto zero"


def buy_only_spends_the_whole_contribution(ctx: Context) -> str:
    """In sola aggiunta il versamento si spende tutto, e non si vende niente.

    'Tutto' vuol dire in strumenti *e* in commissioni: da quando l'intermediario dichiara
    quanto costa un eseguito, dire "verso 5.000 e compro 5.000" sarebbe un consiglio
    ineseguibile -- in cassa ne servirebbero 5.008,85. Quindi

        investito + commissioni + resto = versato

    dove il resto e' quel che l'arrotondamento alle quote intere lascia in cassa (zero,
    se il broker vende frazioni). Se un pezzo mancasse all'appello, ci sarebbe denaro
    consigliato e mai speso -- oppure, peggio, speso e mai dichiarato.
    """
    portfolio = ctx.followed_real()
    contribution = 5000.0
    plan = call(
        "GET",
        f"/portfolios/{portfolio['id']}/rebalance",
        params={
            "contribution": contribution,
            "mode": "buy_only",
        },
    )
    invested = plan["invested"]
    fees = plan["total_commission"]
    residual = plan["residual_cash"]
    if not close(invested + fees + residual, contribution):
        raise AssertionError(
            f"versati {contribution:.2f}, ma investiti {invested:.2f} + commissioni "
            f"{fees:.2f} + resto {residual:.2f} = {invested + fees + residual:.2f}"
        )
    if not close(plan["total_sell"], 0.0):
        raise AssertionError(f"in sola aggiunta ha venduto {plan['total_sell']:.2f}")
    return (
        f"{contribution:.2f} EUR versati = {invested:.2f} investiti + {fees:.2f} di "
        f"commissioni + {residual:.2f} di resto, zero vendite"
    )


def a_pac_instalment_is_all_accounted_for(ctx: Context) -> str:
    """La rata del PAC si spende a quote intere, e ogni centesimo ha un nome.

    In modalita' PAC le quote si comprano intere per scelta, anche dove il
    broker venderebbe frazioni: l'arrotondamento per difetto lascia un resto,
    e l'identita' deve reggere lo stesso --

        investito + commissioni + resto = rata

    con ogni quantita' consigliata senza parte frazionaria. Se una quota
    "rotta" scappasse nel piano, il "realmente investito" mostrato a schermo
    sarebbe una finzione; se l'identita' non tornasse, il resto che promettiamo
    di sommare alla rata del mese prossimo non esisterebbe.
    """
    portfolio = ctx.followed_real()
    instalment = 500.0
    plan = call(
        "GET",
        f"/portfolios/{portfolio['id']}/rebalance",
        params={
            "contribution": instalment,
            "mode": "buy_only",
            "whole_quantities": "true",
        },
    )
    if not plan.get("whole_quantities"):
        raise AssertionError(
            "il piano non dichiara whole_quantities: la modalita' PAC "
            "non e' arrivata al servizio"
        )

    invested = plan["invested"]
    fees = plan["total_commission"]
    residual = plan["residual_cash"]
    if not close(invested + fees + residual, instalment):
        raise AssertionError(
            f"rata {instalment:.2f}, ma investiti {invested:.2f} + commissioni "
            f"{fees:.2f} + resto {residual:.2f} = {invested + fees + residual:.2f}"
        )
    if not close(plan["total_sell"], 0.0):
        raise AssertionError(f"il PAC ha venduto {plan['total_sell']:.2f}")

    bought = 0
    for row in plan["rows"]:
        quantity = row.get("suggested_quantity")
        if not quantity:
            continue
        if quantity % 1:
            raise AssertionError(
                f"{row['card_name']}: {quantity} quote non sono quote intere"
            )
        bought += 1
    if not bought:
        raise Skip("la rata non basta per nemmeno una quota intera")
    return (
        f"rata {instalment:.2f} = {invested:.2f} investiti + {fees:.2f} di "
        f"commissioni + {residual:.2f} di resto, {bought} acquisti a quote intere"
    )


def the_suggested_quantity_costs_the_delta(ctx: Context) -> str:
    """La quantita' consigliata, comprata al prezzo con cui abbiamo valorizzato la
    posizione, deve costare esattamente il delta in euro.

    Era `delta / last_price`: euro diviso valuta di quotazione. Su Microsoft sbagliava
    del 14% (il cambio USD), su un'obbligazione -- che quota in corso -- di cento volte.
    Nessuno se n'era accorto perche' il numero sembrava plausibile. Questo controllo lo
    avrebbe preso il primo giorno.
    """
    portfolio = ctx.followed_real()
    performance = call("GET", f"/portfolios/{portfolio['id']}/performance")
    units = {
        p["card_id"]: p["market_value"] / p["quantity"]
        for p in performance["positions"]
        if p.get("market_value") and p.get("quantity")
    }

    plan = call(
        "GET",
        f"/portfolios/{portfolio['id']}/rebalance",
        params={
            "contribution": 5000,
            "mode": "buy_only",
        },
    )
    checked = 0
    for row in plan["rows"]:
        quantity = row.get("suggested_quantity")
        unit = units.get(row["card_id"])
        if quantity is None or unit is None:
            continue
        cost = quantity * unit
        # Il paragone e' con l'importo *eseguibile*, non con quello ideale: se il broker
        # non vende frazioni, la quantita' e' arrotondata per difetto e costa un po'
        # meno del delta -- il resto e' dichiarato a parte, e non deve sparire.
        if abs(cost - row["effective_value"]) > 0.5:
            raise AssertionError(
                f"{row['card_name']}: {quantity} quote a {unit:.4f} EUR l'una costano "
                f"{cost:.2f}, ma il consiglio e' di investirne {row['effective_value']:.2f}"
            )
        checked += 1
    if not checked:
        raise Skip("nessuna quantita' suggerita da verificare")
    return f"{checked} quantita' consigliate, tutte al prezzo giusto"


def the_entry_plan_spends_exactly_the_sum(ctx: Context) -> str:
    """Le rate sommano alla cifra, ogni rata si spende tutta, lo scostamento non peggiora.

    Un piano che non somma alla cifra che si voleva investire non e' un piano. E ogni
    rata, come ogni versamento, si spende in strumenti *e* in commissioni: cio' che la
    rata compra e' la rata meno quello che l'intermediario si prende per eseguirla.
    """
    portfolio = ctx.followed_real()
    amount, instalments, months = 12000.0, 5, 10
    plan = call(
        "GET",
        f"/portfolios/{portfolio['id']}/entry-plan",
        params={
            "amount": amount,
            "instalments": instalments,
            "months": months,
        },
    )

    total = round(sum(step["amount"] for step in plan["steps"]), 2)
    if not close(total, amount):
        raise AssertionError(f"le rate sommano {total:.2f}, la somma era {amount:.2f}")

    for step in plan["steps"]:
        bought = round(sum(buy["amount"] for buy in step["buys"]), 2)
        expected = round(step["amount"] - step["commission"], 2)
        if not close(bought, expected):
            raise AssertionError(
                f"rata {step['index']}: compra {bought:.2f}, ma la rata e' "
                f"{step['amount']:.2f} meno {step['commission']:.2f} di commissioni"
            )

    if not close(plan["invested"] + plan["total_commission"], amount):
        raise AssertionError(
            f"il piano investe {plan['invested']:.2f} e paga {plan['total_commission']:.2f} "
            f"di commissioni: non fanno {amount:.2f}"
        )

    # Spalmare non e' gratis, e il conto deve dirlo: N rate pagano N commissioni, una
    # sola ne paga una. Il costo del piano non puo' essere inferiore a quello unico.
    if plan["total_commission"] + 0.01 < plan["single_purchase_commission"]:
        raise AssertionError(
            f"il piano in {instalments} rate costa {plan['total_commission']:.2f}, meno di "
            f"un versamento unico ({plan['single_purchase_commission']:.2f}): impossibile"
        )

    # Il piano deve AVVICINARE all'obiettivo. Non "a ogni rata", pero': quella proprieta'
    # valeva finche' le quantita' erano euro, infinitamente divisibili. Da quando si
    # rispettano le quote intere (e i lotti delle obbligazioni), una singola rata puo'
    # allontanare -- e non e' un difetto, e' aritmetica. Se il livellamento vorrebbe
    # mettere 1.440 EUR su un titolo che costa 1.540 EUR a quota, quell'acquisto non e'
    # piccolo: e' impossibile, e i soldi vanno dove si possono spendere. Cio' che resta
    # vero, e che qui si controlla, e' che alla fine del piano si sia piu' vicini
    # all'obiettivo di quanto si fosse all'inizio.
    if plan["final_drift_pct"] > plan["max_drift_pct"] + 0.01:
        raise AssertionError(
            f"il piano allontana dall'obiettivo invece di avvicinare: "
            f"{plan['max_drift_pct']}% -> {plan['final_drift_pct']}%"
        )

    # Con la liquidita' nei pesi, il piano si spende dal conto: ne esce esattamente
    # cio' che si compra piu' cio' che si paga al broker.
    if plan.get("cash_before") is not None:
        spent = plan["invested"] + plan["total_commission"]
        moved = plan["cash_before"] - plan["cash_after"]
        if not close(spent, moved):
            raise AssertionError(
                f"il piano spende {spent:.2f}, ma la liquidita' scende di {moved:.2f}"
            )

    return (
        f"{amount:.2f} EUR in {instalments} rate, "
        f"scostamento {plan['max_drift_pct']}% -> {plan['final_drift_pct']}%"
    )


def the_overlap_is_explained_by_the_shared_companies(ctx: Context) -> str:
    """La sovrapposizione e' la somma dei min: la tabella deve ricostruire la tessera.

    E non puo' superare la copertura piu' bassa dei due snapshot: se lo facesse,
    vorrebbe dire che stiamo rinormalizzando i pesi di nascosto.
    """
    if len(ctx.cards_with_holdings) < 2:
        raise Skip("servono due schede con holdings")
    card_ids = [card["id"] for card in ctx.cards_with_holdings[:4]]
    result = call("POST", "/instruments/holdings/compare", json={"card_ids": card_ids})
    if not result["overlaps"]:
        raise Skip("nessuna coppia confrontabile")

    for pair in result["overlaps"]:
        a, b = pair["card_a_id"], pair["card_b_id"]
        from_table = weight_a = weight_b = 0.0
        for company in result["companies"]:
            weights = {w["card_id"]: w["weight_pct"] for w in company["per_etf"]}
            if a in weights and b in weights:
                from_table += min(weights[a], weights[b])
                weight_a += weights[a]
                weight_b += weights[b]
        if not close(round(from_table, 2), pair["overlap_pct"]):
            raise AssertionError(
                f"{pair['card_a_name']} / {pair['card_b_name']}: la tabella somma "
                f"{from_table:.2f}%, la tessera dice {pair['overlap_pct']}%"
            )
        # Le due letture per verso: quanto di A e' anche in B, e viceversa.
        for side, expected, coverage in (
            ("a", weight_a, pair["coverage_a_pct"]),
            ("b", weight_b, pair["coverage_b_pct"]),
        ):
            declared = pair[f"shared_weight_{side}_pct"]
            if not close(round(expected, 2), declared):
                raise AssertionError(
                    f"{pair['card_a_name']} / {pair['card_b_name']}: peso in comune "
                    f"lato {side} {declared}%, la tabella somma {expected:.2f}%"
                )
            if declared > coverage + 0.01 or pair["overlap_pct"] > declared + 0.01:
                raise AssertionError(
                    f"{pair['card_a_name']} / {pair['card_b_name']}: peso in comune "
                    f"lato {side} {declared}% fuori da [sovrapposizione, copertura]"
                )
        ceiling = min(pair["coverage_a_pct"], pair["coverage_b_pct"])
        if pair["overlap_pct"] > ceiling + 0.01:
            raise AssertionError(
                f"{pair['card_a_name']} / {pair['card_b_name']}: sovrapposizione "
                f"{pair['overlap_pct']}% sopra la copertura {ceiling}%"
            )
    return f"{len(result['overlaps'])} coppie, tutte spiegate dalle societa' in comune"


def the_components_add_up_to_the_model(ctx: Context) -> str:
    """La somma dei contributi delle posizioni fa il rendimento del modello.

    E' la difesa contro la formula facile: peso x rendimento della posizione sembra
    giusto e non lo e', perche' il ribilanciamento sposta valore fra le posizioni
    strada facendo. Su fixture pulite l'errore puo' anche non vedersi -- serve un
    modello vero, con schede che si sono mosse in modo diverso su anni di prezzi.

    Qui la tolleranza e' in punti percentuali, non in centesimi di euro: i contributi
    sono arrotondati a quattro decimali ciascuno, quindi qualche milionesimo di
    scarto sulla somma e' l'arrotondamento.
    """
    model = ctx.first_model()
    result = call(
        "POST",
        "/analysis/compare",
        json={
            "instruments": [],
            "portfolios": [{"portfolio_id": model["id"], "include_components": True}],
            "start_date": "2000-01-01",
            "end_date": date.today().isoformat(),
            "rolling_window_value": 6,
            "rolling_window_unit": "month",
        },
    )

    key = next(
        item["analysis_key"]
        for item in result["instruments"]
        if item.get("parent_key") is None
    )
    components = [
        item for item in result["instruments"] if item.get("parent_key") == key
    ]
    if not components:
        raise Skip(f"'{model['name']}' non ha posizioni con prezzi in cache")

    total = sum(item["contribution_pct"] or 0.0 for item in components)
    model_return = next(
        float(metric["total_return_pct"])
        for metric in result["metrics"]
        if metric["symbol"] == key
    )
    if abs(total - model_return) > 0.01:
        raise AssertionError(
            f"'{model['name']}': i contributi sommano {total:.4f}%, "
            f"il modello rende {model_return:.4f}%"
        )
    return (
        f"'{model['name']}': {len(components)} posizioni, "
        f"contributi {total:.2f}% = rendimento {model_return:.2f}%"
    )


CHECKS: list[Callable[[Context], str]] = [
    attribution_is_additive,
    contribution_is_additive_twice,
    contribution_agrees_with_attribution,
    wealth_adds_up,
    the_wealth_curve_ends_where_the_overview_says,
    the_crypto_block_is_all_that_the_crypto_add,
    the_crypto_curve_ends_where_the_crypto_overview_says,
    the_crypto_groups_add_up_to_the_total,
    crypto_stay_hidden_from_who_does_not_use_them,
    every_aggregate_agrees_on_the_twr,
    a_full_rebalance_is_zero_sum,
    buy_only_spends_the_whole_contribution,
    a_pac_instalment_is_all_accounted_for,
    the_suggested_quantity_costs_the_delta,
    the_entry_plan_spends_exactly_the_sum,
    the_overlap_is_explained_by_the_shared_companies,
    the_components_add_up_to_the_model,
]


def run(ctx: Context) -> Iterator[tuple[str, str, str]]:
    for check in CHECKS:
        name = check.__name__.replace("_", " ")
        try:
            yield "OK", name, check(ctx)
        except Skip as reason:
            yield "SALTATO", name, str(reason)
        except AssertionError as failure:
            yield "ROTTO", name, str(failure)


def main() -> int:
    call("POST", "/auth/login", json={"username": USER, "password": PASS})
    ctx = Context()

    broken = 0
    skipped = 0
    strict = "--strict" in sys.argv[1:]
    print()
    for outcome, name, detail in run(ctx):
        if outcome == "SALTATO":
            skipped += 1
        if outcome == "ROTTO":
            broken += 1
        print(f"  {outcome:<8} {name}")
        print(f"           {detail}")
    print()

    if broken:
        print(
            f"{broken} invarianti non reggono: due modi di calcolare la stessa cosa danno"
        )
        print("numeri diversi, e uno dei due e' sbagliato.")
        return 1
    if strict and skipped:
        print(
            f"Copertura insufficiente: {skipped} invarianti saltati in modalità rigorosa."
        )
        return 1
    print(
        "Tutti gli invarianti reggono."
        if not skipped
        else f"Verifiche eseguite riuscite; {skipped} saltate."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
