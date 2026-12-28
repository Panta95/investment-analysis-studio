"""Indirizzi Bitcoin da una chiave pubblica estesa (xpub), senza dipendenze.

Solo derivazione pubblica (BIP32 «non hardened»): da un xpub di conto si
ottengono gli indirizzi di ricezione (ramo 0) e di resto (ramo 1). Nessuna
chiave privata entra mai nell'app, e da un xpub non se ne ricava nessuna.

Perche' a mano: la libreria candidata (`embit`) non pubblica wheel, e il lock
ARM64 accetta solo wheel. Il codice e' poco e verificato con i vettori di prova
di BIP32, BIP84 e BIP86 (tests/test_crypto_readers.py). Le operazioni sulla
curva sono in Python puro: per qualche decina di indirizzi bastano.

Tipi di conto (Ledger Live esporta sempre «xpub», qualunque sia il tipo):

- `native`  BIP84, P2WPKH, indirizzi bc1q…
- `taproot` BIP86, P2TR, indirizzi bc1p…
- `segwit`  BIP49, P2SH-P2WPKH, indirizzi 3…
- `legacy`  BIP44, P2PKH, indirizzi 1…
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass

ACCOUNT_TYPES = ("native", "taproot", "segwit", "legacy")

# secp256k1
_P = 2**256 - 2**32 - 977
_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
_G = (
    0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
    0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8,
)

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_BECH32 = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
_BECH32M_CONST = 0x2BC830A3

#: Prefissi di versione delle chiavi pubbliche estese di mainnet. Il prefisso di
#: SLIP-132 (ypub, zpub) dice il tipo; xpub non lo dice.
_VERSIONS = {
    bytes.fromhex("0488b21e"): None,  # xpub
    bytes.fromhex("049d7cb2"): "segwit",  # ypub
    bytes.fromhex("04b24746"): "native",  # zpub
}


class XpubError(ValueError):
    """Una chiave estesa illeggibile o di un tipo non ammesso."""


Point = tuple[int, int] | None


def _add(a: Point, b: Point) -> Point:
    if a is None:
        return b
    if b is None:
        return a
    if a[0] == b[0] and (a[1] + b[1]) % _P == 0:
        return None
    if a == b:
        slope = 3 * a[0] * a[0] * pow(2 * a[1], -1, _P)
    else:
        slope = (b[1] - a[1]) * pow(b[0] - a[0], -1, _P)
    x = (slope * slope - a[0] - b[0]) % _P
    return x, (slope * (a[0] - x) - a[1]) % _P


def _jacobian_double(x: int, y: int, z: int) -> tuple[int, int, int]:
    if y == 0:
        return 0, 0, 0
    ysq = y * y % _P
    s = 4 * x * ysq % _P
    m = 3 * x * x % _P
    nx = (m * m - 2 * s) % _P
    return nx, (m * (s - nx) - 8 * ysq * ysq) % _P, 2 * y * z % _P


def _jacobian_add(
    p: tuple[int, int, int], q: tuple[int, int, int]
) -> tuple[int, int, int]:
    if p[2] == 0:
        return q
    if q[2] == 0:
        return p
    z1s, z2s = p[2] * p[2] % _P, q[2] * q[2] % _P
    u1, u2 = p[0] * z2s % _P, q[0] * z1s % _P
    s1, s2 = p[1] * z2s * q[2] % _P, q[1] * z1s * p[2] % _P
    if u1 == u2:
        return _jacobian_double(*p) if s1 == s2 else (0, 0, 0)
    h, r = (u2 - u1) % _P, (s2 - s1) % _P
    h2 = h * h % _P
    h3 = h * h2 % _P
    u1h2 = u1 * h2 % _P
    nx = (r * r - h3 - 2 * u1h2) % _P
    return nx, (r * (u1h2 - nx) - s1 * h3) % _P, h * p[2] * q[2] % _P


def _multiply(k: int, point: Point = _G) -> Point:
    """k volte il punto, in coordinate di Jacobi: un'inversione sola alla fine."""
    if point is None:
        return None
    result = (0, 0, 0)
    addend = (point[0], point[1], 1)
    while k:
        if k & 1:
            result = _jacobian_add(result, addend)
        addend = _jacobian_double(*addend)
        k >>= 1
    if result[2] == 0:
        return None
    z_inv = pow(result[2], -1, _P)
    z_inv2 = z_inv * z_inv % _P
    return result[0] * z_inv2 % _P, result[1] * z_inv2 * z_inv % _P


def _lift_x(x: int, odd: bool) -> tuple[int, int]:
    if x >= _P:
        raise XpubError("Chiave pubblica fuori dalla curva.")
    y_squared = (pow(x, 3, _P) + 7) % _P
    y = pow(y_squared, (_P + 1) // 4, _P)
    if y * y % _P != y_squared:
        raise XpubError("Chiave pubblica fuori dalla curva.")
    if (y & 1) != odd:
        y = _P - y
    return x, y


def _decompress(key: bytes) -> tuple[int, int]:
    if len(key) != 33 or key[0] not in (2, 3):
        raise XpubError("Chiave pubblica non compressa o illeggibile.")
    return _lift_x(int.from_bytes(key[1:], "big"), key[0] == 3)


def _compress(point: tuple[int, int]) -> bytes:
    return bytes([2 + (point[1] & 1)]) + point[0].to_bytes(32, "big")


def _hash160(data: bytes) -> bytes:
    return hashlib.new("ripemd160", hashlib.sha256(data).digest()).digest()


def _tagged_hash(tag: str, data: bytes) -> bytes:
    tag_hash = hashlib.sha256(tag.encode()).digest()
    return hashlib.sha256(tag_hash + tag_hash + data).digest()


def _b58decode_check(text: str) -> bytes:
    number = 0
    for char in text:
        index = _B58.find(char)
        if index < 0:
            raise XpubError("La chiave contiene caratteri non ammessi.")
        number = number * 58 + index
    raw = number.to_bytes((number.bit_length() + 7) // 8, "big")
    raw = b"\x00" * (len(text) - len(text.lstrip("1"))) + raw
    payload, checksum = raw[:-4], raw[-4:]
    if hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4] != checksum:
        raise XpubError(
            "La chiave non torna con la sua somma di controllo: c'è un errore di copia."
        )
    return payload


def _b58encode_check(payload: bytes) -> str:
    raw = payload + hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    number = int.from_bytes(raw, "big")
    text = ""
    while number:
        number, rest = divmod(number, 58)
        text = _B58[rest] + text
    return "1" * (len(raw) - len(raw.lstrip(b"\x00"))) + text


def _bech32_polymod(values: list[int]) -> int:
    generators = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    check = 1
    for value in values:
        top = check >> 25
        check = (check & 0x1FFFFFF) << 5 ^ value
        for i, generator in enumerate(generators):
            if (top >> i) & 1:
                check ^= generator
    return check


def _segwit_address(version: int, program: bytes, hrp: str = "bc") -> str:
    # Gruppi di 5 bit dal programma.
    bits, acc, data = 0, 0, [version]
    for byte in program:
        acc = (acc << 8) | byte
        bits += 8
        while bits >= 5:
            bits -= 5
            data.append((acc >> bits) & 31)
    if bits:
        data.append((acc << (5 - bits)) & 31)
    constant = 1 if version == 0 else _BECH32M_CONST
    expanded = [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]
    polymod = _bech32_polymod(expanded + data + [0] * 6) ^ constant
    checksum = [(polymod >> 5 * (5 - i)) & 31 for i in range(6)]
    return hrp + "1" + "".join(_BECH32[d] for d in data + checksum)


@dataclass(frozen=True)
class ExtendedKey:
    key: bytes
    chain_code: bytes
    depth: int
    #: Il tipo detto dal prefisso (ypub, zpub), o None per «xpub».
    implied_type: str | None

    def child(self, index: int) -> ExtendedKey:
        if index < 0 or index >= 2**31:
            raise XpubError("Da un xpub si derivano solo figli non protetti.")
        digest = hmac.new(
            self.chain_code, self.key + index.to_bytes(4, "big"), hashlib.sha512
        ).digest()
        tweak = int.from_bytes(digest[:32], "big")
        if tweak >= _N:  # pragma: no cover - probabilita' 2^-127
            raise XpubError("Indice non derivabile.")
        point = _add(_multiply(tweak), _decompress(self.key))
        if point is None:  # pragma: no cover - probabilita' 2^-127
            raise XpubError("Indice non derivabile.")
        return ExtendedKey(_compress(point), digest[32:], self.depth + 1, None)


def parse_xpub(text: str) -> ExtendedKey:
    """Una chiave pubblica estesa di mainnet (xpub, ypub, zpub)."""
    cleaned = text.strip()
    if cleaned[:4] in ("xprv", "yprv", "zprv", "tprv"):
        raise XpubError(
            "Questa è una chiave privata: non inserirla mai. Serve la chiave pubblica (xpub)."
        )
    payload = _b58decode_check(cleaned)
    if len(payload) != 78:
        raise XpubError("Lunghezza della chiave non valida.")
    version = payload[:4]
    if version not in _VERSIONS:
        raise XpubError(
            "Serve una chiave pubblica estesa di mainnet: xpub, ypub o zpub."
        )
    key = payload[45:78]
    _decompress(key)
    return ExtendedKey(key, payload[13:45], payload[4], _VERSIONS[version])


def account_type(key: ExtendedKey, declared: str | None) -> str:
    """Il tipo da usare: quello dichiarato, o quello del prefisso SLIP-132."""
    if declared and declared not in ACCOUNT_TYPES:
        raise XpubError("Tipo di conto non riconosciuto.")
    if key.implied_type and declared and declared != key.implied_type:
        raise XpubError(
            f"Il prefisso della chiave indica un conto «{key.implied_type}», "
            f"non «{declared}»."
        )
    chosen = declared or key.implied_type
    if chosen is None:
        raise XpubError(
            "Da un xpub non si capisce il tipo di conto: indicalo "
            "(Native SegWit, Taproot, SegWit, Legacy)."
        )
    return chosen


def address(key: ExtendedKey, kind: str) -> str:
    """L'indirizzo di una chiave pubblica, secondo il tipo di conto."""
    if kind == "native":
        return _segwit_address(0, _hash160(key.key))
    if kind == "taproot":
        internal = _lift_x(int.from_bytes(key.key[1:], "big"), odd=False)
        tweak = int.from_bytes(
            _tagged_hash("TapTweak", internal[0].to_bytes(32, "big")), "big"
        )
        output = _add(internal, _multiply(tweak))
        if output is None:  # pragma: no cover - probabilita' 2^-127
            raise XpubError("Chiave non utilizzabile per Taproot.")
        return _segwit_address(1, output[0].to_bytes(32, "big"))
    if kind == "segwit":
        script = b"\x00\x14" + _hash160(key.key)
        return _b58encode_check(b"\x05" + _hash160(script))
    if kind == "legacy":
        return _b58encode_check(b"\x00" + _hash160(key.key))
    raise XpubError("Tipo di conto non riconosciuto.")


def derive(key: ExtendedKey, kind: str, branch: int, index: int) -> str:
    """L'indirizzo `branch/index` sotto il conto: ramo 0 ricezione, 1 resto.

    Per una serie di indirizzi conviene derivare il ramo una volta sola e
    chiamare `address(ramo.child(i), kind)`.
    """
    return address(key.child(branch).child(index), kind)


def fingerprint(key: ExtendedKey) -> str:
    """Un'impronta corta della chiave, per riconoscerla senza mostrarla tutta."""
    return _hash160(key.key)[:4].hex()
