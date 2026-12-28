"""Cio' che c'e' da fare, detto in testata invece che dentro le pagine giuste.

La app sa gia' tutto: le cedole attese e non registrate (coupon_suggestions), gli interessi da
registrare (interest suggestions), i prezzi fermi (soglie in price_freshness).
Ma lo dice solo a chi apre la pagina giusta. Questo servizio non calcola niente
di nuovo: interroga gli stessi servizi delle pagine, cosi' il pallino e la
pagina non possono mai dire due cose diverse. Niente e-mail o push: la app e'
locale, chi la apre deve vedere subito cosa c'e' da fare.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from app.db.portfolios import list_portfolios
from app.schemas.reminders import ReminderItem, ReminderListResponse
from app.services.accounts import AccountService
from app.services.interest import InterestService
from app.services.price_freshness import STALE_DAYS, days_since
from app.services.real_portfolios import RealPortfolioService


def _plural(count: int, singular: str, plural: str) -> str:
    return singular if count == 1 else plural


class ReminderService:
    def __init__(self) -> None:
        self._accounts = AccountService()
        self._interest = InterestService()
        self._real_portfolios = RealPortfolioService()

    def list(self, user_id: str, *, admin: bool = False) -> ReminderListResponse:
        items: list[ReminderItem] = []
        if admin:
            failed = failed_backup()
            if failed:
                items.append(failed)

        for portfolio in list_portfolios(user_id, kind="real"):
            portfolio_id = str(portfolio["id"])
            portfolio_name = str(portfolio["name"])

            coupons = self._real_portfolios.coupon_suggestions(user_id, portfolio_id)
            if coupons.total:
                items.append(
                    ReminderItem(
                        kind="coupon",
                        count=coupons.total,
                        message=(
                            f"{coupons.total} "
                            f"{_plural(coupons.total, 'cedola attesa', 'cedole attese')}"
                            " senza movimento: carica la contabile"
                        ),
                        portfolio_id=portfolio_id,
                        portfolio_name=portfolio_name,
                    )
                )

            # Stesso segnale (e stessa soglia) dell'avviso nella pagina del
            # portafoglio: i prezzi PIU' RECENTI sono vecchi, quindi il
            # controvalore non e' di oggi. Un titolo rimasto indietro rispetto
            # agli altri invece resta un avviso di pagina: e' un sospetto da
            # leggere nel contesto della posizione, non un'azione da contare.
            positions = self._real_portfolios.open_positions(user_id, portfolio_id)
            dated = [str(p.price_date) for p in positions if p.price_date]
            if dated:
                newest = max(dated)
                age = days_since(newest)
                if age is not None and age > STALE_DAYS:
                    items.append(
                        ReminderItem(
                            kind="stale_prices",
                            count=1,
                            message=f"Prezzi fermi al {newest} ({age} giorni)",
                            portfolio_id=portfolio_id,
                            portfolio_name=portfolio_name,
                        )
                    )

            # Gemello del precedente, per l'altro dato che invecchia. Si conta
            # sulle stesse righe che la pagina segnala -- non si ricalcola
            # niente qui -- cosi' il pallino e la pagina non possono dire due
            # cose diverse. Una voce sola per portafoglio, con quante posizioni:
            # una per fondo sarebbe un elenco, non un promemoria.
            count = sum(
                1 for position in positions if position.holdings_age_days is not None
            )
            if count:
                items.append(
                    ReminderItem(
                        kind="stale_holdings",
                        count=1,
                        message=(
                            f"{count} "
                            f"{_plural(count, 'composizione ferma', 'composizioni ferme')}"
                            " da aggiornare"
                        ),
                        portfolio_id=portfolio_id,
                        portfolio_name=portfolio_name,
                    )
                )

        for account in self._accounts.list(user_id).results:
            interest = self._interest.suggestions(user_id, account.id)
            if interest.total:
                items.append(
                    ReminderItem(
                        kind="interest",
                        count=interest.total,
                        message=(
                            f"{interest.total} "
                            f"{_plural(interest.total, 'periodo di interessi', 'periodi di interessi')}"
                            " da registrare"
                        ),
                        account_id=account.id,
                        account_name=account.name,
                    )
                )

        # Prima le azioni da registrare, poi gli aggiornamenti da fare: il
        # pallino conta cose da FARE, e i dati fermi sono i meno urgenti. Fra i
        # due, i prezzi vengono prima: fermano il controvalore, mentre una
        # composizione ferma sposta solo le distribuzioni.
        from app.services.tax.engine import resolve_profile
        from app.services.tax.wallets import list_wallets, today, wallet_inputs

        seen = set()
        current = {}
        for wallet in list_wallets(user_id):
            _, rows, *_ = wallet_inputs(user_id, wallet["id"], fingerprinted=False)
            for row in rows:
                card_id = row["card_id"]
                if card_id in seen:
                    continue
                # One profile document per card: what matters is today and
                # the fiscal date of each row, as replay_tax resolves it.
                document = row["profile_document"]
                if card_id not in current:
                    current[card_id] = resolve_profile(document, today())
                if (
                    current[card_id].get("profile_warning")
                    or resolve_profile(document, row["fiscal_date"])["profile_warning"]
                ):
                    seen.add(card_id)
                    items.append(
                        ReminderItem(
                            kind="tax",
                            count=1,
                            message="Periodo o profilo fiscale da aggiornare",
                            card_id=card_id,
                            portfolio_name=row["card_name"],
                        )
                    )
        items += crypto_reminders(user_id)
        order = {
            "backup": -1,
            "crypto": 0,
            "tax": 0,
            "coupon": 1,
            "interest": 2,
            "stale_prices": 3,
            "stale_holdings": 4,
        }
        items.sort(key=lambda item: order[item.kind])
        return ReminderListResponse(
            results=items,
            total=sum(item.count for item in items),
        )


def failed_backup() -> ReminderItem | None:
    """Il backup automatico fallito, finche' non ne arriva uno dopo."""
    from app.db.automation import states
    from app.services.backups import BackupService

    state = states().get(("backup", "database"))
    if not state or state.get("status") != "error" or not state.get("last_attempt_at"):
        return None
    failed_at = datetime.fromisoformat(state["last_attempt_at"])
    try:
        newest = BackupService().list()
    except Exception:  # noqa: BLE001 - elenco dei backup illeggibile: il promemoria resta
        newest = []
    if newest and datetime.fromisoformat(newest[0].created_at).astimezone() > failed_at:
        return None
    return ReminderItem(
        kind="backup",
        count=1,
        message="Il backup automatico non è riuscito",
    )


#: Una venue che non si legge da tanti giorni ha un problema che non passa da
#: solo: e' una cosa da fare. Una lettura fallita una volta si ritenta.
CRYPTO_FAILING_DAYS = 3
#: Saldi dichiarati a mano piu' vecchi di cosi': da confermare o aggiornare.
CRYPTO_DECLARED_DAYS = 30


def crypto_reminders(user_id: str) -> list[ReminderItem]:
    """Le cose da fare della sezione Cripto, per chi la usa.

    - chiavi degli exchange in scadenza o rifiutate: stesse soglie e stessi
      messaggi della pagina «Wallet ed exchange» (crypto/exchanges.py);
    - venue che non si leggono da piu' di CRYPTO_FAILING_DAYS giorni: una
      lettura fallita una volta per la rete si ritenta da sola, e la pagina la
      mostra; tre giorni di fila no;
    - venue manuali con saldi dichiarati piu' di CRYPTO_DECLARED_DAYS giorni fa.
    """
    from app.db import crypto as crypto_db
    from app.db.users import get_user_by_id
    from app.services.crypto import exchanges

    user = get_user_by_id(user_id)
    if not user or not user.get("crypto_enabled"):
        return []
    venues = {v["id"]: v for v in crypto_db.list_venues(user_id)}
    items = _crypto_failing(user_id, venues) + _crypto_declared(user_id, venues)
    for credential in crypto_db.list_credentials(user_id):
        venue = venues.get(credential["venue_id"])
        if venue is None or venue["archived"]:
            continue
        left = exchanges.days_left(credential.get("expires_at"))
        if left is not None and left <= exchanges.EXPIRY_WARNING_DAYS:
            message = exchanges.key_expiry_message(venue["name"], left)
        elif (
            credential.get("status") == "error"
            and credential.get("error_code") == "authentication"
        ):
            message = f"{venue['name']} rifiuta la chiave API: sostituiscila."
        else:
            continue
        items.append(
            ReminderItem(
                kind="crypto",
                count=1,
                message=message,
                venue_id=venue["id"],
                venue_name=venue["name"],
            )
        )
    return items


def _crypto_since(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _crypto_failing(user_id: str, venues: dict[str, dict]) -> list[ReminderItem]:
    """Wallet ed exchange la cui ultima lettura riuscita e' di giorni fa.

    Un indirizzo mai letto conta dal giorno in cui e' stato aggiunto. La
    chiave rifiutata ha il suo promemoria, qui non si ripete.
    """
    from app.db import crypto as crypto_db

    limit = datetime.now(UTC) - timedelta(days=CRYPTO_FAILING_DAYS)
    since: dict[str, datetime] = {}
    addresses = {a["id"]: a for a in crypto_db.list_addresses(user_id)}
    for read in crypto_db.list_reads(user_id):
        address = addresses.get(read["address_id"])
        if read["status"] != "error" or address is None:
            continue
        last = _crypto_since(read.get("ok_at") or address.get("created_at"))
        if last is not None and last < limit:
            venue_id = address["venue_id"]
            since[venue_id] = min(since.get(venue_id, last), last)
    for credential in crypto_db.list_credentials(user_id):
        if (
            credential.get("status") != "error"
            or credential.get("error_code") == "authentication"
        ):
            continue
        last = _crypto_since(credential.get("ok_at") or credential.get("created_at"))
        if last is not None and last < limit:
            since[credential["venue_id"]] = last
    items = []
    for venue_id, last in since.items():
        venue = venues.get(venue_id)
        if venue is None or venue["archived"]:
            continue
        items.append(
            ReminderItem(
                kind="crypto",
                count=1,
                message=f"{venue['name']} non si legge dal "
                f"{last.astimezone().strftime('%d/%m/%Y')}: controlla le Verifiche.",
                venue_id=venue_id,
                venue_name=venue["name"],
            )
        )
    return items


def _crypto_declared(user_id: str, venues: dict[str, dict]) -> list[ReminderItem]:
    """Venue manuali con un saldo e la dichiarazione vecchia di oltre un mese."""
    from app.db import crypto as crypto_db
    from app.services.crypto.prices import utc_today

    limit = (utc_today() - timedelta(days=CRYPTO_DECLARED_DAYS)).isoformat()
    newest: dict[str, str] = {}
    holding: set[str] = set()
    for row in crypto_db.latest_balances(user_id):
        venue_id = row["venue_id"]
        newest[venue_id] = max(newest.get(venue_id, ""), str(row["snapshot_day"]))
        if row.get("asset_id") and Decimal(str(row["quantity"])) != 0:
            holding.add(venue_id)
    items = []
    for venue_id, day in newest.items():
        venue = venues.get(venue_id)
        if (
            venue is None
            or venue["archived"]
            or venue["kind"] != "manual"
            or venue_id not in holding
            or day >= limit
        ):
            continue
        items.append(
            ReminderItem(
                kind="crypto",
                count=1,
                message=f"{venue['name']}: saldi dichiarati il "
                f"{date.fromisoformat(day).strftime('%d/%m/%Y')}, "
                "confermali o aggiornali.",
                venue_id=venue_id,
                venue_name=venue["name"],
            )
        )
    return items
