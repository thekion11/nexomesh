"""Emparejamiento inicial con código de un solo uso (PIN alfanumérico) o QR.

Código: 10 símbolos base32 Crockford (≈50 bits), p.ej. "7KQ2M-X9D4T", válido 120 s,
un solo uso, máx. 5 intentos fallidos. La clave de emparejamiento se deriva con scrypt,
así que un vecino del Wi-Fi familiar que capture el intercambio no puede descifrarlo por
fuerza bruta (2^50 × scrypt). El QR contiene el mismo código + IPs del nodo anfitrión.

  Joiner                                         Anfitrión (ya en la malla)
    | <---- baliza UDP {"nexopair":1,"pid"} ----- |   (solo mientras la ventana está abierta)
    | POST /pair/join {pid, nonce, ct=K(join)} -> |   K = scrypt(código, "nexopair:"+pid)
    | <- {nonce, ct=K(welcome: mesh_id, mesh_key, |
    |        members, revoked)} ----------------- |   la ventana se cierra (un solo uso)
"""
import json, os, secrets, time
from .crypto import scrypt_key, aes_encrypt, aes_decrypt, CryptoError
from .util import b64e, b64d, now_ms

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"   # Crockford: sin I, L, O, U
WINDOW_S = 120
MAX_FAILS = 5

def normalize(code: str) -> str:
    c = code.upper().replace("-", "").replace(" ", "")
    return c.replace("O", "0").replace("I", "1").replace("L", "1")

def pair_key(code: str, pid: str) -> bytes:
    return scrypt_key(normalize(code), f"nexopair:{pid}".encode())

def parse_qr(uri: str) -> dict:
    """nexomesh://pair?pid=..&c=..&h=ip1,ip2&p=47801"""
    from urllib.parse import urlparse, parse_qs
    u = urlparse(uri)
    q = {k: v[0] for k, v in parse_qs(u.query).items()}
    return {"pid": q["pid"], "code": q["c"], "hosts": q.get("h", "").split(","), "port": int(q.get("p", 47801))}


class PairingWindow:
    def __init__(self, host_ips: list[str], http_port: int):
        self.pid = secrets.token_hex(4)
        self.code = "".join(secrets.choice(ALPHABET) for _ in range(10))
        self.expires = time.time() + WINDOW_S
        self.fails = 0
        self.used = False
        self.key = pair_key(self.code, self.pid)
        self.uri = f"nexomesh://pair?pid={self.pid}&c={self.code}&h={','.join(host_ips)}&p={http_port}"

    @property
    def pretty_code(self) -> str: return f"{self.code[:5]}-{self.code[5:]}"
    @property
    def open(self) -> bool: return not self.used and time.time() < self.expires and self.fails < MAX_FAILS

    def handle_join(self, req: dict, make_welcome) -> dict:
        """make_welcome(joiner_info) -> dict con mesh_id, mesh_key, members, revoked."""
        if not self.open or req.get("pid") != self.pid:
            raise PermissionError("ventana de emparejamiento cerrada")
        try:
            info = json.loads(aes_decrypt(self.key, b64d(req["nonce"]), b64d(req["ct"]),
                                          f"join:{self.pid}".encode()))
        except (CryptoError, KeyError, ValueError):
            self.fails += 1
            raise PermissionError("código incorrecto")
        if abs(now_ms() - info.get("ts", 0)) > 120_000:
            raise PermissionError("solicitud caducada")
        welcome = make_welcome(info)
        self.used = True
        n, ct = aes_encrypt(self.key, json.dumps(welcome).encode(), f"welcome:{self.pid}".encode())
        return {"nonce": b64e(n), "ct": b64e(ct)}

    def beacon(self, name: str, http_port: int) -> dict:
        return {"nexopair": 1, "pid": self.pid, "name": name, "port": http_port,
                "ttl": int(self.expires - time.time())}


def build_join_request(code: str, pid: str, node_id: str, pub: bytes, name: str, platform: str):
    key = pair_key(code, pid)
    info = {"node_id": node_id, "pub": b64e(pub), "name": name, "platform": platform, "ts": now_ms()}
    n, ct = aes_encrypt(key, json.dumps(info).encode(), f"join:{pid}".encode())
    return key, {"pid": pid, "nonce": b64e(n), "ct": b64e(ct)}

def open_welcome(key: bytes, pid: str, resp: dict) -> dict:
    return json.loads(aes_decrypt(key, b64d(resp["nonce"]), b64d(resp["ct"]), f"welcome:{pid}".encode()))
