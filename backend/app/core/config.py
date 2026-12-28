import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_DIR = Path(__file__).resolve().parents[3]

#: Prefisso delle variabili sul Raspberry (/etc/analisi-investimenti/analisi-investimenti.env,
#: standard di casa). Il codice legge i nomi senza prefisso: ANALISI_<NOME> vale come
#: <NOME>, e vince su un <NOME> gia' presente. In sviluppo il .env resta senza prefisso.
PREFISSO_ENV = "ANALISI_"


def adotta_prefisso(environ=os.environ) -> None:
    for chiave, valore in list(environ.items()):
        if chiave.startswith(PREFISSO_ENV) and len(chiave) > len(PREFISSO_ENV):
            environ[chiave[len(PREFISSO_ENV) :]] = valore


adotta_prefisso()
load_dotenv(PROJECT_DIR / ".env", override=False)
load_dotenv(BACKEND_DIR / ".env", override=False)


def installed_commit() -> str | None:
    """Commit del codice in uso: file COMMIT (vecchie release) o HEAD del checkout git.

    Con `hl` il codice e' un checkout su un commit preciso (HEAD staccato): .git/HEAD
    contiene direttamente l'hash. In sviluppo HEAD punta a un ramo.
    """
    try:
        return (PROJECT_DIR / "COMMIT").read_text().strip()[:64] or None
    except OSError:
        pass
    try:
        head = (PROJECT_DIR / ".git" / "HEAD").read_text().strip()
        if head.startswith("ref: "):
            head = (PROJECT_DIR / ".git" / head[5:]).read_text().strip()
    except OSError:
        return None
    return head[:64] if all(c in "0123456789abcdef" for c in head) and head else None


def _data_dir_predefinita() -> Path | None:
    """Sotto systemd (StateDirectory=) i dati stanno in <STATE_DIRECTORY>/data."""
    stato = os.getenv("STATE_DIRECTORY", "").split(":")[0].strip()
    return Path(stato) / "data" if stato else None


@dataclass(frozen=True)
class Settings:
    root_dir: Path = BACKEND_DIR
    project_dir: Path = PROJECT_DIR
    frontend_dir: Path = project_dir / "frontend"
    data_dir: Path = root_dir / "data"
    db_path: Path = data_dir / "market_cache.sqlite3"
    frontend_dist_dir: Path = frontend_dir / "dist"
    cors_origins: tuple[str, ...] = ()
    session_cookie_name: str = "investment_session"
    session_ttl_hours: float = 720.0
    session_cookie_secure: bool = False
    #: IP dei reverse proxy di cui fidarsi per X-Forwarded-For. Vuoto = l'IP del
    #: client e' il peer TCP e l'header si ignora: chiunque puo' scriverlo, e un
    #: header creduto sulla parola farebbe scegliere all'attaccante il suo
    #: contatore di throttle.
    trusted_proxies: tuple[str, ...] = ()
    #: CoinGecko (anagrafica, prezzo corrente, serie di controllo delle cripto).
    #: Piano Demo: chiave gratuita, URL api.coingecko.com. Un piano a pagamento
    #: cambia URL e intestazione: si sceglie dall'URL (pro-api).
    coingecko_api_key: str = ""
    coingecko_api_url: str = "https://api.coingecko.com/api/v3"
    #: Etherscan API V2: una chiave per molte reti EVM (scoperta dei token).
    etherscan_api_key: str = ""
    #: Server Esplora per i saldi Bitcoin, in ordine: il secondo e' il ripiego.
    #: blockstream.info per primo: nella prova dell'11/11/2026 mempool.space ha
    #: rifiutato le richieste dopo una trentina di indirizzi.
    bitcoin_esplora_urls: tuple[str, ...] = (
        "https://blockstream.info/api",
        "https://mempool.space/api",
    )
    #: Endpoint delle reti EVM che sostituiscono i predefiniti (services/crypto/
    #: networks.py): EVM_RPC_<RETE> per il JSON-RPC, EVM_INDEXER_<RETE> per
    #: l'API in stile Etherscan che trova i token («none» la spegne).
    evm_rpc_overrides: dict[str, str] = field(default_factory=dict)
    evm_indexer_overrides: dict[str, str] = field(default_factory=dict)
    #: Solana (SOLANA_RPC_URL) e catene Cosmos (COSMOS_LCD_<CATENA>, per
    #: esempio COSMOS_LCD_OSMOSIS): sostituiscono gli endpoint predefiniti.
    solana_rpc_url: str = ""
    cosmos_lcd_overrides: dict[str, str] = field(default_factory=dict)
    #: Chiave maestra che cifra le chiavi API degli exchange nel database
    #: (Fernet, 44 caratteri). Sta in app.env, fuori dal database e dai backup:
    #: un ripristino senza di lei conserva tutto tranne le credenziali.
    crypto_secrets_key: str = ""
    #: Host delle API degli exchange: le entita' europee, le sole provate.
    bybit_api_url: str = "https://api.bybit.eu"
    okx_api_url: str = "https://eea.okx.com"

    def __post_init__(self) -> None:
        # DATA_DIR permette di puntare l'app a un archivio dati alternativo (es. una
        # sandbox separata dai dati reali, o un'istanza di prova su un'altra porta).
        # Senza la variabile il comportamento resta identico a prima.
        data_dir_raw = os.getenv("DATA_DIR")
        if data_dir_raw and data_dir_raw.strip():
            data_dir = Path(data_dir_raw).expanduser()
        else:
            data_dir = _data_dir_predefinita()
        if data_dir is not None:
            object.__setattr__(self, "data_dir", data_dir)
            object.__setattr__(self, "db_path", data_dir / "market_cache.sqlite3")

        ttl_raw = os.getenv("SESSION_TTL_HOURS", "720")
        try:
            ttl_hours = float(ttl_raw)
        except ValueError:
            ttl_hours = 720.0
        object.__setattr__(self, "session_ttl_hours", max(ttl_hours, 1.0))
        object.__setattr__(
            self,
            "session_cookie_secure",
            os.getenv("SESSION_COOKIE_SECURE", "false").strip().lower()
            in {"1", "true", "yes", "on"},
        )
        origins = os.getenv("CORS_ORIGINS", "http://localhost:5173")
        object.__setattr__(
            self,
            "cors_origins",
            tuple(origin.strip() for origin in origins.split(",") if origin.strip()),
        )
        object.__setattr__(
            self, "coingecko_api_key", os.getenv("COINGECKO_API_KEY", "").strip()
        )
        coingecko_url = os.getenv("COINGECKO_API_URL", "").strip().rstrip("/")
        if coingecko_url:
            object.__setattr__(self, "coingecko_api_url", coingecko_url)
        object.__setattr__(
            self, "etherscan_api_key", os.getenv("ETHERSCAN_API_KEY", "").strip()
        )
        object.__setattr__(
            self, "crypto_secrets_key", os.getenv("CRYPTO_SECRETS_KEY", "").strip()
        )
        for name, attribute in (
            ("BYBIT_API_URL", "bybit_api_url"),
            ("OKX_API_URL", "okx_api_url"),
            ("SOLANA_RPC_URL", "solana_rpc_url"),
        ):
            url = os.getenv(name, "").strip().rstrip("/")
            if url:
                object.__setattr__(self, attribute, url)
        esplora = [
            url.strip().rstrip("/")
            for url in os.getenv("BITCOIN_ESPLORA_URLS", "").split(",")
            if url.strip()
        ]
        if esplora:
            object.__setattr__(self, "bitcoin_esplora_urls", tuple(esplora))
        for prefix, attribute in (
            ("EVM_RPC_", "evm_rpc_overrides"),
            ("EVM_INDEXER_", "evm_indexer_overrides"),
            ("COSMOS_LCD_", "cosmos_lcd_overrides"),
        ):
            object.__setattr__(
                self,
                attribute,
                {
                    name[len(prefix) :].lower(): value.strip().rstrip("/")
                    for name, value in os.environ.items()
                    if name.startswith(prefix) and value.strip()
                },
            )
        proxies = os.getenv("TRUSTED_PROXY_IPS", "")
        object.__setattr__(
            self,
            "trusted_proxies",
            tuple(proxy.strip() for proxy in proxies.split(",") if proxy.strip()),
        )


settings = Settings()
