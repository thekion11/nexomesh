"""Servidor HTTP multimedia ligero: catálogo de carpetas autorizadas + streaming con
Range, tokens firmados de corta duración y límite de tasa de bits por recurso compartido.
"""
from __future__ import annotations
import asyncio, hashlib, hmac, mimetypes, os, time
from pathlib import Path
from urllib.parse import quote
from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse
from .crypto import hkdf
from .util import b64e, b64d

MEDIA_EXT = {".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wav", ".wma",
             ".mp4", ".mkv", ".webm", ".avi", ".mov"}
TOKEN_TTL_S = 6 * 3600
CHUNK = 64 * 1024

class MediaService:
    def __init__(self, shares, node_id: str, mesh_key_fn):
        self.shares = {s.name: s for s in shares}
        self.node_id = node_id
        self._mesh_key_fn = mesh_key_fn

    def _key(self) -> bytes:
        mk = self._mesh_key_fn()
        if not mk:
            raise HTTPException(503, "nodo no emparejado")
        return hkdf(mk, "nexomesh/media-token/v1")

    def resolve(self, share: str, rel: str) -> Path:
        s = self.shares.get(share)
        if not s:
            raise HTTPException(404, "recurso no compartido")
        root = Path(s.path).resolve()
        p = (root / rel).resolve()
        if p != root and root not in p.parents:      # anti path-traversal (../, symlinks fuera)
            raise HTTPException(403, "ruta fuera de la carpeta autorizada")
        if not p.exists():
            raise HTTPException(404, "no existe")
        return p

    def allowed(self, share: str, node_id: str) -> bool:
        s = self.shares.get(share)
        return bool(s) and ("*" in s.allow or node_id in s.allow)

    def list(self, share: str, rel: str, requester: str) -> dict:
        if not self.allowed(share, requester):
            raise PermissionError("sin permiso para este recurso")
        p = self.resolve(share, rel)
        if not p.is_dir():
            raise ValueError("no es una carpeta")
        dirs, files = [], []
        for e in sorted(p.iterdir(), key=lambda x: x.name.lower()):
            if e.name.startswith("."):
                continue
            r = str(e.relative_to(Path(self.shares[share].path).resolve())).replace("\\", "/")
            if e.is_dir():
                dirs.append({"name": e.name, "path": r})
            elif e.suffix.lower() in MEDIA_EXT:
                files.append({"name": e.name, "path": r, "size": e.stat().st_size})
        return {"share": share, "path": rel, "dirs": dirs, "files": files}

    def shares_info(self) -> list[dict]:
        return [{"name": s.name, "max_kbps": s.max_kbps} for s in self.shares.values()]

    # ---------- tokens ----------
    @staticmethod
    def mint(key: bytes, owner: str, share: str, rel: str, for_node: str, ttl: int = TOKEN_TTL_S) -> str:
        exp = int(time.time()) + ttl
        msg = f"{owner}|{share}|{rel}|{exp}|{for_node}".encode()
        return f"{exp}.{for_node}.{b64e(hmac.new(key, msg, hashlib.sha256).digest()[:20])}"

    def mint_url(self, base: str, owner: str, share: str, rel: str, for_node: str) -> str:
        tok = self.mint(self._key(), owner, share, rel, for_node)
        return f"{base}/media/stream/{quote(share)}/{quote(rel)}?t={tok}"

    def check(self, share: str, rel: str, tok: str) -> str:
        try:
            exp_s, for_node, sig = tok.split(".", 2)
            exp = int(exp_s)
        except ValueError:
            raise HTTPException(401, "token inválido")
        if exp < time.time():
            raise HTTPException(401, "token caducado")
        msg = f"{self.node_id}|{share}|{rel}|{exp}|{for_node}".encode()
        good = b64e(hmac.new(self._key(), msg, hashlib.sha256).digest()[:20])
        if not hmac.compare_digest(good, sig):
            raise HTTPException(401, "token inválido")
        if not self.allowed(share, for_node):
            raise HTTPException(403, "nodo sin permiso")
        return for_node

    # ---------- streaming ----------
    async def stream(self, request: Request, share: str, rel: str, tok: str):
        self.check(share, rel, tok)
        p = self.resolve(share, rel)
        if not p.is_file() or p.suffix.lower() not in MEDIA_EXT:
            raise HTTPException(404, "no es un archivo multimedia")
        size = p.stat().st_size
        start, end = 0, size - 1
        rng = request.headers.get("range")
        status = 200
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].split(",")[0].partition("-")
            try:
                if a:
                    start = int(a); end = int(b) if b else end
                else:
                    start = max(0, size - int(b))
            except ValueError:
                raise HTTPException(416, "rango inválido")
            if start > end or start >= size:
                raise HTTPException(416, "rango inválido")
            end = min(end, size - 1); status = 206
        bps = self.shares[share].max_kbps * 125   # kbit/s -> bytes/s

        async def gen():
            t0, sent = time.monotonic(), 0
            with open(p, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(CHUNK, left))
                    if not chunk:
                        break
                    left -= len(chunk); sent += len(chunk)
                    yield chunk
                    if bps > 0:   # cubo de tokens simple: no adelantarse al ritmo permitido
                        ahead = sent / bps - (time.monotonic() - t0)
                        if ahead > 0:
                            await asyncio.sleep(ahead)

        headers = {"Accept-Ranges": "bytes", "Content-Length": str(end - start + 1),
                   "Cache-Control": "no-store"}
        if status == 206:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        return StreamingResponse(gen(), status_code=status, media_type=mime, headers=headers)
