"""Almacén de secretos del nodo: identidad Ed25519, mesh_key y lista de miembros.

En Windows el fichero se protege con DPAPI (ligado a tu usuario de Windows): copiarlo
a otra máquina o a otro usuario lo vuelve ilegible. En Linux/macOS se usa chmod 600.
La bóveda de contraseñas es independiente y requiere la llave maestra (ver vault.py).
"""
import json, os, sys, threading
from pathlib import Path
from .crypto import new_identity, priv_bytes, pub_bytes, load_priv, node_id_from_pub
from .util import b64e, b64d, now_ms, sha256_hex, canonical

# ---------- DPAPI (Windows) ----------
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def _blob(data: bytes):
        buf = ctypes.create_string_buffer(data, len(data))
        return _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    def _dpapi(data: bytes, protect: bool) -> bytes:
        crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
        src, _keep = _blob(data)
        out = _BLOB()
        fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
        if not fn(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(out)):  # UI_FORBIDDEN
            raise OSError("DPAPI falló")
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            kernel32.LocalFree(out.pbData)

    def protect(b: bytes) -> bytes: return b"DPAPI" + _dpapi(b, True)
    def unprotect(b: bytes) -> bytes: return _dpapi(b[5:], False) if b.startswith(b"DPAPI") else b
else:
    def protect(b: bytes) -> bytes: return b
    def unprotect(b: bytes) -> bytes: return b


class KeyStore:
    def __init__(self, path: Path, node_name: str):
        self.path = path
        self._lock = threading.RLock()
        if path.exists():
            self.d = json.loads(unprotect(path.read_bytes()))
        else:
            k = new_identity()
            self.d = {"priv": b64e(priv_bytes(k)), "name": node_name, "mesh": None}
            self._save()
        self.priv = load_priv(b64d(self.d["priv"]))
        self.pub = pub_bytes(self.priv)
        self.node_id = node_id_from_pub(self.pub)
        if node_name and self.d.get("name") != node_name:
            self.d["name"] = node_name
            self._save()

    def _save(self):
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_bytes(protect(json.dumps(self.d).encode()))
            if sys.platform != "win32":
                os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)

    # ---------- Malla ----------
    @property
    def name(self) -> str: return self.d["name"]
    @property
    def paired(self) -> bool: return self.d.get("mesh") is not None
    @property
    def mesh_id(self) -> str | None: return self.d["mesh"]["id"] if self.paired else None
    @property
    def mesh_key(self) -> bytes | None: return b64d(self.d["mesh"]["key"]) if self.paired else None

    def create_mesh(self):
        """Funda una malla nueva (este nodo será su primer miembro)."""
        key = os.urandom(32)
        self.d["mesh"] = {"id": sha256_hex(key)[:8] + os.urandom(2).hex(), "key": b64e(key),
                          "members": {}, "revoked": []}
        self.add_member(self.node_id, self.pub, self.name, self.d.get("platform", ""))
        self._save()

    def join_mesh(self, mesh_id: str, mesh_key_b64: str, members: dict, revoked: list):
        self.d["mesh"] = {"id": mesh_id, "key": mesh_key_b64, "members": {}, "revoked": list(revoked)}
        self.merge_members(members, revoked)
        self.add_member(self.node_id, self.pub, self.name)
        self._save()

    def leave_mesh(self):
        self.d["mesh"] = None
        self._save()

    def add_member(self, node_id: str, pub: bytes, name: str, platform: str = ""):
        with self._lock:
            m = self.d["mesh"]
            if node_id in m["revoked"]:
                return
            if node_id_from_pub(pub) != node_id:
                raise ValueError("node_id no corresponde a la clave pública")
            m["members"][node_id] = {"pub": b64e(pub), "name": name, "added": now_ms(), "platform": platform}
            self._save()

    def revoke(self, node_id: str):
        """Revoca un nodo. NOTA: para expulsión real hay que rotar la mesh_key (ver SECURITY.md)."""
        with self._lock:
            m = self.d["mesh"]
            m["members"].pop(node_id, None)
            if node_id not in m["revoked"]:
                m["revoked"].append(node_id)
            self._save()

    def members(self) -> dict:
        return dict(self.d["mesh"]["members"]) if self.paired else {}

    def revoked(self) -> list:
        return list(self.d["mesh"]["revoked"]) if self.paired else []

    def merge_members(self, members: dict, revoked: list) -> bool:
        """Unión de miembros (CRDT tipo 2P-set: una revocación es permanente)."""
        changed = False
        with self._lock:
            m = self.d["mesh"]
            for nid in revoked:
                if nid not in m["revoked"]:
                    m["revoked"].append(nid); changed = True
                if m["members"].pop(nid, None):
                    changed = True
            for nid, info in members.items():
                if nid in m["revoked"] or nid in m["members"]:
                    continue
                if node_id_from_pub(b64d(info["pub"])) != nid:
                    continue  # entrada inconsistente: ignorar
                m["members"][nid] = info; changed = True
            if changed:
                self._save()
        return changed

    def members_hash(self) -> str:
        m = self.d["mesh"]
        return sha256_hex(canonical({"m": sorted(m["members"]), "r": sorted(m["revoked"])}))[:16]

    def pubkey_of(self, node_id: str) -> bytes | None:
        info = self.members().get(node_id)
        return b64d(info["pub"]) if info else None
