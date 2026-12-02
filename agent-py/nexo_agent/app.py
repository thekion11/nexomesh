"""API HTTP/WebSocket del agente.

Superficie expuesta a la LAN (autenticada criptográficamente):
  POST /mesh/rpc               sobre firmado + cifrado de un miembro
  POST /pair/join              solo mientras hay ventana de emparejamiento abierta
  GET  /media/stream/{s}/{p}   requiere token HMAC de la malla
Superficie local (solo 127.0.0.1, Host local y cabecera X-Nexo anti-CSRF):
  /, /api/*, /ui/ws
"""
import asyncio, io, ipaddress, json, logging
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response

from .crypto import CryptoError
from .node import Node, RouteError
from .util import local_ipv4
from .vault import VaultLocked
from . import system_control as sysc

log = logging.getLogger("nexo.app")
STATIC = Path(__file__).parent / "static"
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}


def best_local_ip_for(peer_ip: str) -> str:
    """Mi IP más adecuada para que `peer_ip` me alcance (misma subred o Tailscale)."""
    try:
        pip = ipaddress.ip_address(peer_ip)
    except ValueError:
        pip = None
    ifs = local_ipv4()
    for i in ifs:
        if pip and i["broadcast"]:
            net = ipaddress.ip_network(f"{i['ip']}/{_prefix(i)}", strict=False)
            if pip in net:
                return i["ip"]
    for i in ifs:
        if pip and i["tailscale"] and str(pip).startswith("100."):
            return i["ip"]
    return ifs[0]["ip"] if ifs else "127.0.0.1"

def _prefix(i) -> int:
    import psutil, socket
    for a in psutil.net_if_addrs().get(i["if"], []):
        if a.family == socket.AF_INET and a.address == i["ip"]:
            return ipaddress.ip_network(f"0.0.0.0/{a.netmask}").prefixlen
    return 24


def create_app(node: Node) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        await node.start()
        yield
        await node.stop()

    app = FastAPI(title="NexoMesh Agent", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    def is_local(request) -> bool:
        if node.cfg.ui_allow_remote:
            return True
        host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
        return request.client and request.client.host in LOCAL_HOSTS and host in LOCAL_HOSTS

    @app.middleware("http")
    async def guard(request: Request, call_next):
        p = request.url.path
        if p == "/" or p.startswith("/api/") or p.startswith("/static/"):
            if not is_local(request):
                return JSONResponse({"detail": "solo accesible desde este equipo"}, 403)
            if p.startswith("/api/") and request.headers.get("x-nexo") != "1":
                return JSONResponse({"detail": "falta cabecera X-Nexo"}, 403)
        try:
            return await call_next(request)
        except VaultLocked as e:
            return JSONResponse({"detail": str(e)}, 423)
        except (RouteError, ValueError, KeyError, PermissionError) as e:
            return JSONResponse({"detail": str(e) or e.__class__.__name__}, 400)

    # ---------------- malla (LAN) ----------------
    @app.get("/health")
    async def health():
        return {"app": "nexomesh", "proto": 1}

    @app.post("/mesh/rpc")
    async def mesh_rpc(request: Request):
        if not node.ks.paired:
            raise HTTPException(503, "no emparejado")
        try:
            env = await request.json()
            return await node.handle_rpc(env)
        except (CryptoError, json.JSONDecodeError) as e:
            raise HTTPException(401, f"rechazado: {e}")

    @app.post("/pair/join")
    async def pair_join(request: Request):
        try:
            return node.handle_pair_join(await request.json())
        except PermissionError as e:
            raise HTTPException(403, str(e))

    @app.get("/media/stream/{share}/{path:path}")
    async def media_stream(share: str, path: str, t: str, request: Request):
        return await node.media.stream(request, share, path, t)

    # ---------------- UI local ----------------
    @app.get("/")
    async def index():
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})

    @app.websocket("/ui/ws")
    async def ui_ws(ws: WebSocket):
        origin = ws.headers.get("origin", "")
        host = origin.split("//")[-1].rsplit(":", 1)[0]
        if not node.cfg.ui_allow_remote and (ws.client.host not in LOCAL_HOSTS or host not in LOCAL_HOSTS):
            await ws.close(code=4403); return
        await ws.accept()
        try:
            while True:
                await ws.send_json(node.snapshot())
                try:
                    await asyncio.wait_for(ws.receive_text(), timeout=1.5)
                except asyncio.TimeoutError:
                    pass
        except (WebSocketDisconnect, RuntimeError):
            pass

    @app.get("/api/state")
    async def state():
        return node.snapshot()

    @app.post("/api/cmd")
    async def cmd(body: dict):
        return await node.route(body.get("to"), body["action"], body.get("args") or {})

    # ----- emparejamiento -----
    @app.post("/api/pair/open")
    async def pair_open():
        w = node.open_pairing()
        return {"code": w.pretty_code, "uri": w.uri, "ttl": 120}

    @app.post("/api/pair/join")
    async def pair_join_local(body: dict):
        return await node.join(code=body.get("code", ""), qr=body.get("qr", ""))

    @app.get("/api/pair/qr.svg")
    async def pair_qr():
        if not node.pairing or not node.pairing.open:
            raise HTTPException(404, "sin ventana abierta")
        return Response(_qr_svg(node.pairing.uri), media_type="image/svg+xml")

    @app.post("/api/members/revoke")
    async def revoke(body: dict):
        node.ks.revoke(body["node_id"]); node.peers.forget(body["node_id"])
        node.event("members", f"nodo {body['node_id']} revocado")
        return {"ok": True}

    @app.post("/api/mesh/leave")
    async def leave():
        node.ks.leave_mesh(); node.event("mesh", "Este nodo abandonó la malla")
        return {"ok": True}

    # ----- bóveda -----
    @app.post("/api/vault/create")
    async def v_create(body: dict):
        await asyncio.to_thread(node.vault.create, body["master"]); return {"ok": True}

    @app.post("/api/vault/unlock")
    async def v_unlock(body: dict):
        await asyncio.to_thread(node.vault.unlock, body["master"])
        node._spawn(node.sync_vault_all())
        return {"ok": True}

    @app.post("/api/vault/lock")
    async def v_lock():
        node.vault.lock(); return {"ok": True}

    @app.get("/api/vault/entries")
    async def v_list():
        return node.vault.list()

    @app.get("/api/vault/entries/{eid}")
    async def v_get(eid: str):
        return node.vault.get(eid)

    @app.post("/api/vault/entries")
    async def v_upsert(body: dict):
        return node.vault.upsert(body)

    @app.delete("/api/vault/entries/{eid}")
    async def v_delete(eid: str):
        node.vault.delete(eid); return {"ok": True}

    @app.post("/api/vault/copy")
    async def v_copy(body: dict):
        """Copia el secreto al portapapeles de cualquier nodo (local o remoto)."""
        e = node.vault.get(body["id"])
        text = e.get(body.get("field", "secret")) or ""
        to = {"node": body.get("node") or "self"}
        return await node.route(to, "clipboard.set", {"text": text, "clear_after": node.cfg.clipboard_clear_s})

    @app.get("/api/vault/wifi-qr/{eid}")
    async def v_wifi_qr(eid: str):
        e = node.vault.get(eid)
        if e["type"] != "wifi":
            raise HTTPException(400, "no es una red Wi-Fi")
        esc = lambda s: "".join(("\\" + c) if c in '\\;,:"' else c for c in (s or ""))
        sec = e.get("security") or "WPA"
        return Response(_qr_svg(f"WIFI:T:{sec};S:{esc(e.get('ssid'))};P:{esc(e.get('secret'))};;"),
                        media_type="image/svg+xml", headers={"Cache-Control": "no-store"})

    @app.get("/api/vault/current-wifi")
    async def v_cur_wifi():
        w = await asyncio.to_thread(sysc.current_wifi)
        if not w:
            raise HTTPException(404, "no disponible en este sistema / sin Wi-Fi")
        return w

    # ----- multimedia -----
    @app.get("/api/media/list")
    async def m_list(node_id: str = "self", share: str = "", path: str = ""):
        return await node.route({"node": node_id}, "media.list", {"share": share, "path": path})

    @app.post("/api/media/play")
    async def m_play(body: dict):
        """Reproduce owner:share/path en el nodo destino (por defecto, quien tenga los JBL)."""
        owner = body.get("owner") or node.id
        owner = node.id if owner == "self" else owner
        to = body.get("to") or {"cap": "audio.bt"}
        caps, _ = node.capabilities()
        if to.get("cap"):
            cands = node.peers.resolve(to["cap"], caps, node.probes.battery, node.id)
            if not cands:
                raise RouteError(f"ningún nodo tiene {to['cap']} ahora mismo")
        else:
            cands = [node.id if to.get("node") in ("self", None) else to["node"]]
        errors = []
        for target in cands:
            if owner == node.id:
                host = "127.0.0.1" if target == node.id else best_local_ip_for(node.peers.get(target).src_addr)
                port = node.cfg.http_port
            else:
                op = node.peers.get(owner)
                if not op:
                    raise RouteError("nodo propietario no visible")
                host, port = op.src_addr, op.port
            url = node.media.mint_url(f"http://{host}:{port}", owner, body["share"], body["path"], target)
            try:
                return await node.route({"node": target}, "media.play",
                                        {"url": url, "title": body["path"].rsplit("/", 1)[-1]})
            except RouteError as e:
                errors.append(str(e))
        raise RouteError("; ".join(errors))

    return app


def _qr_svg(data: str) -> bytes:
    import qrcode, qrcode.image.svg
    img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2)
    buf = io.BytesIO(); img.save(buf)
    return buf.getvalue()
