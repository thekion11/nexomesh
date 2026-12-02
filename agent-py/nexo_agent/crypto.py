"""Primitivas criptográficas.

- Identidad del nodo: Ed25519 (firma de cada sobre).
- Cifrado de transporte y almacenamiento: AES-256-GCM (nonce de 96 bits aleatorio).
- Derivación de subclaves: HKDF-SHA256 a partir de la mesh_key.
- Derivación desde contraseña / código de emparejamiento: scrypt.
"""
import os
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.exceptions import InvalidSignature, InvalidTag

from .util import b64e, b64d, canonical, now_ms, sha256_hex

class CryptoError(Exception):
    pass

def aes_encrypt(key: bytes, plaintext: bytes, aad: bytes = b"") -> tuple[bytes, bytes]:
    nonce = os.urandom(12)
    return nonce, AESGCM(key).encrypt(nonce, plaintext, aad or None)

def aes_decrypt(key: bytes, nonce: bytes, ct: bytes, aad: bytes = b"") -> bytes:
    try:
        return AESGCM(key).decrypt(nonce, ct, aad or None)
    except InvalidTag as e:
        raise CryptoError("autenticación AES-GCM fallida") from e

def hkdf(key: bytes, info: str, length: int = 32) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=None, info=info.encode()).derive(key)

def scrypt_key(secret: str, salt: bytes, n: int = 2**15, r: int = 8, p: int = 1) -> bytes:
    return Scrypt(salt=salt, length=32, n=n, r=r, p=p).derive(secret.encode())

# ---------- Identidad ----------
def new_identity() -> Ed25519PrivateKey:
    return Ed25519PrivateKey.generate()

def priv_bytes(k: Ed25519PrivateKey) -> bytes:
    return k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())

def pub_bytes(k: Ed25519PrivateKey) -> bytes:
    return k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)

def load_priv(b: bytes) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(b)

def node_id_from_pub(pub: bytes) -> str:
    return sha256_hex(pub)[:16]

def verify(pub: bytes, sig: bytes, msg: bytes) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(pub).verify(sig, msg)
        return True
    except (InvalidSignature, ValueError):
        return False

# ---------- Sobre (envelope) de la malla ----------
ENVELOPE_MAX_SKEW_MS = 60_000

def seal(mesh_id: str, mesh_key: bytes, node_id: str, priv: Ed25519PrivateKey, inner: dict) -> dict:
    """Cifra `inner` con la transport key y firma la cabecera + ciphertext."""
    tkey = hkdf(mesh_key, "nexomesh/transport/v1")
    hdr = {"v": 1, "mesh": mesh_id, "from": node_id, "ts": now_ms()}
    nonce, ct = aes_encrypt(tkey, canonical(inner), canonical(hdr))
    env = {**hdr, "nonce": b64e(nonce), "ct": b64e(ct)}
    env["sig"] = b64e(priv.sign(canonical(env)))
    return env

def open_envelope(env: dict, mesh_id: str, mesh_key: bytes, pubkey_lookup) -> dict:
    """Valida malla, ventana temporal, firma Ed25519 y descifra. Devuelve el inner.

    `pubkey_lookup(node_id) -> bytes | None` resuelve claves públicas de miembros confiables.
    Lanza CryptoError ante cualquier anomalía.
    """
    try:
        if env.get("v") != 1 or env.get("mesh") != mesh_id:
            raise CryptoError("malla/versión desconocida")
        if abs(now_ms() - int(env["ts"])) > ENVELOPE_MAX_SKEW_MS:
            raise CryptoError("sobre fuera de ventana temporal")
        pub = pubkey_lookup(env["from"])
        if pub is None:
            raise CryptoError("emisor no es miembro confiable")
        body = {k: env[k] for k in ("v", "mesh", "from", "ts", "nonce", "ct")}
        if not verify(pub, b64d(env["sig"]), canonical(body)):
            raise CryptoError("firma inválida")
        hdr = {k: env[k] for k in ("v", "mesh", "from", "ts")}
        tkey = hkdf(mesh_key, "nexomesh/transport/v1")
        import json
        return json.loads(aes_decrypt(tkey, b64d(env["nonce"]), b64d(env["ct"]), canonical(hdr)))
    except (KeyError, ValueError, TypeError) as e:
        raise CryptoError(f"sobre malformado: {e}") from e
