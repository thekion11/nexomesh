"""Bóveda de credenciales cifrada (contraseñas, claves Wi-Fi, tokens).

Formato en disco (vault.json):
  {"v":1,"kdf":{"alg":"scrypt","salt":..,"n":32768,"r":8,"p":1},
   "check":{nonce,ct},          # verifica la llave maestra
   "nonce":..,"ct":..}          # AES-256-GCM del JSON de entradas

Cada entrada lleva `updated` (ms) y `deleted` (lápida) para sincronizar entre nodos
con resolución Last-Writer-Wins; empates se rompen por `origin` (node_id).
"""
from __future__ import annotations
import json, os, threading, time, uuid
from pathlib import Path
from .crypto import scrypt_key, aes_encrypt, aes_decrypt, CryptoError
from .util import b64e, b64d, now_ms, sha256_hex, canonical

ENTRY_TYPES = ("password", "wifi", "token", "note")
FIELDS = ("title", "username", "secret", "url", "ssid", "security", "notes", "tags")

# Sal fija de la clave de sincronización: todos tus nodos con la MISMA llave maestra
# derivan la misma sync_key, así que las entradas viajan cifradas extremo a extremo
# (además del cifrado de transporte de la malla). Un nodo con la mesh_key pero sin la
# llave maestra no puede leer ni inyectar entradas.
SYNC_SALT = b"nexomesh/vault-sync/v1"

class VaultLocked(Exception):
    pass

class Vault:
    def __init__(self, path: Path, node_id: str, autolock_min: int = 10):
        self.path, self.node_id = path, node_id
        self.autolock_s = autolock_min * 60
        self._key: bytes | None = None
        self._sync_key: bytes | None = None
        self._entries: dict[str, dict] = {}
        self._last_use = 0.0
        self._lock = threading.RLock()
        self.on_change = None  # callback para disparar sincronización

    # ---------- ciclo de vida ----------
    @property
    def exists(self) -> bool: return self.path.exists()

    @property
    def unlocked(self) -> bool:
        if self._key and self.autolock_s and time.time() - self._last_use > self.autolock_s:
            self.lock()
        return self._key is not None

    def create(self, master: str):
        if self.exists:
            raise ValueError("la bóveda ya existe")
        if len(master) < 10:
            raise ValueError("la llave maestra debe tener al menos 10 caracteres")
        salt = os.urandom(16)
        self._kdf = {"alg": "scrypt", "salt": b64e(salt), "n": 2**15, "r": 8, "p": 1}
        key, sync_key = scrypt_key(master, salt), scrypt_key(master, SYNC_SALT)
        # Asignar todo junto y con _last_use al día: si no, el autobloqueo (consultado desde otro
        # hilo durante el scrypt) puede borrar _key a mitad de la creación.
        with self._lock:
            self._touch()
            self._key, self._sync_key, self._entries = key, sync_key, {}
            self._save()

    def unlock(self, master: str):
        raw = json.loads(self.path.read_text())
        k = raw["kdf"]
        key = scrypt_key(master, b64d(k["salt"]), k["n"], k["r"], k["p"])
        try:
            aes_decrypt(key, b64d(raw["check"]["nonce"]), b64d(raw["check"]["ct"]), b"check")
            data = aes_decrypt(key, b64d(raw["nonce"]), b64d(raw["ct"]), b"vault")
        except CryptoError:
            raise ValueError("llave maestra incorrecta")
        sync_key = scrypt_key(master, SYNC_SALT)
        entries = json.loads(data)["entries"]
        with self._lock:
            self._touch()
            self._kdf, self._key, self._sync_key, self._entries = k, key, sync_key, entries

    def lock(self):
        self._key = None
        self._sync_key = None
        self._entries = {}

    def _touch(self): self._last_use = time.time()

    def _require(self):
        if not self.unlocked:
            raise VaultLocked("bóveda bloqueada")
        self._touch()

    def _save(self):
        with self._lock:
            cn, cc = aes_encrypt(self._key, b"nexomesh-vault", b"check")
            n, ct = aes_encrypt(self._key, canonical({"entries": self._entries}), b"vault")
            raw = {"v": 1, "kdf": self._kdf, "check": {"nonce": b64e(cn), "ct": b64e(cc)},
                   "nonce": b64e(n), "ct": b64e(ct)}
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(raw))
            if os.name != "nt":
                os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)

    def _changed(self):
        self._save()
        if self.on_change:
            self.on_change()

    # ---------- CRUD ----------
    def list(self, include_secrets=False) -> list[dict]:
        self._require()
        out = []
        for e in self._entries.values():
            if e.get("deleted"):
                continue
            d = dict(e)
            if not include_secrets:
                d["secret"] = "••••••" if e.get("secret") else ""
            out.append(d)
        return sorted(out, key=lambda e: (e["type"], e.get("title", "").lower()))

    def get(self, entry_id: str) -> dict:
        self._require()
        e = self._entries.get(entry_id)
        if not e or e.get("deleted"):
            raise KeyError(entry_id)
        return dict(e)

    def upsert(self, data: dict) -> dict:
        self._require()
        typ = data.get("type", "password")
        if typ not in ENTRY_TYPES:
            raise ValueError("tipo inválido")
        eid = data.get("id") or uuid.uuid4().hex
        base = self._entries.get(eid, {})
        e = {**base, **{k: data[k] for k in FIELDS if k in data}, "id": eid, "type": typ,
             "updated": now_ms(), "origin": self.node_id, "deleted": False}
        self._entries[eid] = e
        self._changed()
        return e

    def delete(self, entry_id: str):
        self._require()
        if entry_id in self._entries:
            self._entries[entry_id] = {"id": entry_id, "type": self._entries[entry_id]["type"],
                                       "deleted": True, "updated": now_ms(), "origin": self.node_id}
            self._changed()

    # ---------- Sincronización ----------
    def manifest(self) -> dict[str, list]:
        self._require()
        return {eid: [e["updated"], e["origin"]] for eid, e in self._entries.items()}

    def digest(self) -> str | None:
        if not self.unlocked:
            return None
        return sha256_hex(canonical(sorted((k, v["updated"]) for k, v in self._entries.items())))[:16]

    @staticmethod
    def _newer(a: list, b: list | None) -> bool:
        """¿La versión a=[updated, origin] gana sobre b?"""
        return b is None or (a[0], a[1]) > (b[0], b[1])

    def diff_against(self, remote_manifest: dict) -> tuple[list[dict], list[str]]:
        """Devuelve (entradas mías más nuevas que las remotas, ids que necesito del remoto)."""
        mine = self.manifest()
        give = [dict(self._entries[i]) for i, v in mine.items() if self._newer(v, remote_manifest.get(i))]
        want = [i for i, v in remote_manifest.items() if self._newer(v, mine.get(i))]
        return give, want

    def merge(self, entries: list[dict]) -> int:
        self._require()
        n = 0
        for e in entries:
            eid = e.get("id")
            if not eid or e.get("type") not in ENTRY_TYPES:
                continue
            cur = self._entries.get(eid)
            if self._newer([e["updated"], e["origin"]], [cur["updated"], cur["origin"]] if cur else None):
                self._entries[eid] = e; n += 1
        if n:
            self._save()  # sin on_change: evita tormentas de sincronización
        return n

    # ---------- Cifrado E2E de entradas en tránsito ----------
    def seal_entries(self, entries: list[dict]) -> dict:
        self._require()
        n, ct = aes_encrypt(self._sync_key, canonical(entries), b"vault-sync")
        return {"nonce": b64e(n), "ct": b64e(ct)}

    def open_entries(self, blob: dict) -> list[dict]:
        self._require()
        try:
            return json.loads(aes_decrypt(self._sync_key, b64d(blob["nonce"]), b64d(blob["ct"]), b"vault-sync"))
        except CryptoError:
            raise ValueError("el otro nodo usa una llave maestra distinta")
