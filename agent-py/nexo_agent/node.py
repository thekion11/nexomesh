"""Nodo de la malla: latidos, enrutamiento dinámico por capacidades, RPC cifrado,
relevo (Nodo Puente) y sincronización de bóveda y miembros."""
import asyncio, collections, logging, os, secrets, time
import httpx

from . import system_control as sysc, __version__
from .config import Config
from .crypto import seal, open_envelope, CryptoError
from .discovery import Discovery
from .keystore import KeyStore
from .media_server import MediaService
from .modules.tv import build_tvs, KEYS as TV_KEYS
from .pairing import PairingWindow, build_join_request, open_welcome, parse_qr
from .peers import PeerTable, cap_matches
from .probes import ProbeLoop
from .util import local_ipv4, now_ms, b64d
from .vault import Vault, VaultLocked

log = logging.getLogger("nexo.node")
MAX_HOPS = 2

class RouteError(Exception):
    pass


class Node:
    def __init__(self, cfg: Config, extra_caps: list[str] | None = None, fake_bt: dict | None = None):
        self.cfg = cfg
        cfg.dir.mkdir(parents=True, exist_ok=True)
        self.ks = KeyStore(cfg.dir / "node.key", cfg.node_name)
        self.ks.d["platform"] = cfg.platform
        self.vault = Vault(cfg.dir / "vault.json", self.ks.node_id, cfg.vault_autolock_min)
        self.vault.on_change = lambda: self._spawn(self.sync_vault_all())
        self.peers = PeerTable(cfg.peer_timeout_s)
        self.probes = ProbeLoop(cfg.bt_audio_patterns)
        if fake_bt is not None:
            self.probes.override = fake_bt
        self.extra_caps = list(extra_caps or [])
        self.media = MediaService(cfg.media_shares, self.ks.node_id, lambda: self.ks.mesh_key)
        self.tvs = build_tvs(cfg.tvs, cfg.dir)
        self.disc = Discovery(cfg.udp_port, cfg.static_peers, self._on_packet)
        self.pairing: PairingWindow | None = None
        self.pair_beacons: dict[str, dict] = {}
        self.events = collections.deque(maxlen=150)
        self._seen: dict[str, float] = {}
        self._seq = 0
        self._boot = secrets.token_hex(3)
        self._last_sync: dict[str, float] = {}
        self._tasks: set[asyncio.Task] = set()
        self.http: httpx.AsyncClient | None = None
        self.started = time.time()
        self.handlers = {
            "ping": self._h_ping, "system.info": self._h_info,
            "media.key": self._h_media_key, "media.volume": self._h_volume,
            "media.play": self._h_play, "media.stop": self._h_stop, "media.list": self._h_media_list,
            "clipboard.set": self._h_clip, "notify.show": self._h_notify, "notify.watch": self._h_notify,
            "tv.key": self._h_tv_key, "tv.launch": self._h_tv_launch,
            "members.get": self._h_members, "vault.sync": self._h_vault_sync, "vault.push": self._h_vault_push,
        }

    # ---------------- ciclo de vida ----------------
    @property
    def id(self) -> str: return self.ks.node_id

    def event(self, kind: str, msg: str, **kw):
        e = {"t": now_ms(), "kind": kind, "msg": msg, **kw}
        self.events.appendleft(e)
        log.info("[%s] %s", kind, msg)

    def _spawn(self, coro):
        try:
            t = asyncio.get_running_loop().create_task(coro)
        except RuntimeError:
            coro.close(); return
        self._tasks.add(t); t.add_done_callback(self._tasks.discard)

    async def start(self):
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=3.0), trust_env=False)
        self.probes.poll_once() if self.probes.override is not None else None
        self.probes.start()
        await self.disc.start()
        if self.ks.paired and self.cfg.mdns:
            self.disc.start_mdns(self.id, self.ks.mesh_id[:6], self.cfg.http_port)
        self._spawn(self._heartbeat_loop())
        self._spawn(self._housekeeping_loop())
        self.event("start", f"Nodo {self.ks.name} ({self.id}) iniciado; "
                            f"{'malla ' + self.ks.mesh_id if self.ks.paired else 'SIN EMPAREJAR'}")

    async def stop(self):
        for t in list(self._tasks):
            t.cancel()
        self.probes.stop(); self.disc.close()
        if self.http:
            await self.http.aclose()

    # ---------------- capacidades / latido ----------------
    def capabilities(self) -> tuple[list[str], dict]:
        caps = ["media.control", "audio.out", "clipboard", "notify"]
        details = {}
        for alias, dev in self.probes.bt_matches.items():
            caps.append(f"audio.bt:{alias}")
            details[f"audio.bt:{alias}"] = {"device": dev, "connected": True}
        for alias, tv in self.tvs.items():
            caps.append(f"tv:{alias}"); details[f"tv:{alias}"] = tv.info()
        for s in self.media.shares:
            caps.append(f"media.share:{s}")
        if self.vault.unlocked:
            caps.append("vault.unlocked")
        caps += [c for c in self.extra_caps if c not in caps]
        return caps, details

    def heartbeat_body(self) -> dict:
        caps, details = self.capabilities()
        return {"name": self.ks.name, "platform": self.cfg.platform, "ver": __version__,
                "port": self.cfg.http_port, "addrs": [i["ip"] for i in local_ipv4()][:8],
                "caps": caps, "details": details, "battery": self.probes.battery,
                "vault": {"unlocked": self.vault.unlocked, "digest": self.vault.digest()},
                "members_hash": self.ks.members_hash(), "boot": self._boot,
                "uptime": int(time.time() - self.started)}

    def _seal(self, inner: dict) -> dict:
        return seal(self.ks.mesh_id, self.ks.mesh_key, self.id, self.ks.priv, inner)

    def _open(self, env: dict) -> dict:
        inner = open_envelope(env, self.ks.mesh_id, self.ks.mesh_key, self.ks.pubkey_of)
        rkey = f"{env['from']}:{env['nonce']}"
        if rkey in self._seen:
            raise CryptoError("repetición detectada (replay)")
        self._seen[rkey] = time.time()
        return inner

    async def _heartbeat_loop(self):
        while True:
            try:
                if self.ks.paired:
                    self._seq += 1
                    self.disc.send(self._seal({"type": "heartbeat", "seq": self._seq, "body": self.heartbeat_body()}))
                if self.pairing and self.pairing.open:
                    self.disc.send(self.pairing.beacon(self.ks.name, self.cfg.http_port))
            except Exception as e:
                log.warning("latido falló: %s", e)
            await asyncio.sleep(self.cfg.heartbeat_s if not (self.pairing and self.pairing.open) else 2)

    async def _housekeeping_loop(self):
        alive_prev: set[str] = set()
        while True:
            await asyncio.sleep(3)
            cut = time.time() - 150
            self._seen = {k: v for k, v in self._seen.items() if v > cut}
            self.pair_beacons = {k: v for k, v in self.pair_beacons.items() if v["seen"] > time.time() - 10}
            alive = {p.node_id for p in self.peers.alive()}
            for nid in alive_prev - alive:
                p = self.peers.get(nid)
                self.event("peer.down", f"{p.name if p else nid} dejó de emitir latidos")
            alive_prev = alive
            if self.pairing and not self.pairing.open and not self.pairing.used and time.time() > self.pairing.expires:
                self.event("pair", "Ventana de emparejamiento caducada"); self.pairing = None

    # ---------------- recepción UDP ----------------
    def _on_packet(self, msg: dict, src: str):
        if msg.get("nexopair") == 1:
            if not (self.pairing and msg.get("pid") == self.pairing.pid):
                self.pair_beacons[msg.get("pid", "?")] = {**msg, "host": src, "seen": time.time()}
            return
        if not self.ks.paired or msg.get("from") == self.id or msg.get("mesh") != self.ks.mesh_id:
            return
        try:
            inner = self._open(msg)
        except CryptoError as e:
            log.debug("descartado sobre de %s: %s", src, e)
            return
        if inner.get("type") != "heartbeat":
            return
        nid = msg["from"]
        peer, is_new = self.peers.update(nid, inner.get("body", {}), src, inner.get("seq", 0))
        if is_new:
            self.event("peer.up", f"{peer.name} ({peer.platform}) visible en {src} vía {peer.via}")
        if peer.via == "tailscale" or src in self.cfg.static_peers:
            self.disc.peer_unicast.add(src)     # mantener latidos unicast fuera de la LAN
        if peer.members_hash and peer.members_hash != self.ks.members_hash():
            self._throttled(f"m:{nid}", 15, self.sync_members(nid))
        v = peer.vault or {}
        if self.vault.unlocked and v.get("unlocked") and v.get("digest") != self.vault.digest():
            self._throttled(f"v:{nid}", 10, self.sync_vault(nid))

    def _throttled(self, key: str, every: float, coro):
        if time.time() - self._last_sync.get(key, 0) < every:
            coro.close(); return
        self._last_sync[key] = time.time()
        self._spawn(coro)

    # ---------------- RPC ----------------
    async def rpc(self, node_id: str, action: str, args: dict, to: dict | None = None,
                  hops: int = 0, path: list[str] | None = None) -> dict:
        peer = self.peers.get(node_id)
        if not peer:
            raise RouteError(f"nodo {node_id} desconocido")
        inner = {"type": "cmd", "id": secrets.token_hex(8), "action": action, "args": args,
                 "to": to, "hops": hops, "path": (path or []) + [self.id]}
        last_err = None
        for addr in peer.candidate_addrs():
            t0 = time.perf_counter()
            try:
                r = await self.http.post(f"http://{addr}:{peer.port}/mesh/rpc", json=self._seal(inner))
            except httpx.HTTPError as e:
                last_err = e; continue
            peer.rtt_ms = round((time.perf_counter() - t0) * 1000, 1)
            if r.status_code != 200:
                raise RouteError(f"{peer.name}: HTTP {r.status_code} {r.text[:200]}")
            res = self._open(r.json())
            if res.get("id") != inner["id"]:
                raise RouteError("respuesta no corresponde a la petición")
            if not res.get("ok"):
                raise RouteError(f"{peer.name}: {res.get('error')}")
            return res
        raise RouteError(f"{peer.name} inalcanzable: {last_err}")

    async def handle_rpc(self, env: dict) -> dict:
        """Entrada HTTP /mesh/rpc. Siempre responde un sobre firmado."""
        inner = self._open(env)     # lanza CryptoError -> 401
        origin = env["from"]
        rid = inner.get("id")
        try:
            if inner.get("type") != "cmd":
                raise ValueError("tipo no soportado")
            to, action, args = inner.get("to"), inner["action"], inner.get("args") or {}
            path = list(inner.get("path") or [])[:8]
            hops = min(int(inner.get("hops", 0)), MAX_HOPS)
            local_caps, _ = self.capabilities()
            if to and to.get("cap") and not any(cap_matches(c, to["cap"]) for c in local_caps):
                if hops <= 0:
                    raise RouteError(f"este nodo no tiene {to['cap']}")
                # Nodo Puente: reenvía a quien sí tiene la capacidad
                out = await self.route(to, action, args, hops=hops - 1, path=path, origin=origin)
                return self._seal({"type": "cmd.result", "id": rid, "ok": True, **out})
            result = await self.run_local(action, args, origin)
            body = {"type": "cmd.result", "id": rid, "ok": True, "node": self.id, "result": result}
        except Exception as e:
            body = {"type": "cmd.result", "id": rid, "ok": False, "error": str(e)}
        return self._seal(body)

    async def run_local(self, action: str, args: dict, origin: str) -> dict:
        h = self.handlers.get(action)
        if not h:
            raise ValueError(f"acción desconocida: {action}")
        return await h(args, origin)

    async def route(self, to: dict | None, action: str, args: dict, hops: int = MAX_HOPS,
                    path: list[str] | None = None, origin: str | None = None) -> dict:
        """Enruta una orden: {"node": id} | {"cap": "audio.bt:jbl"} | None (= local)."""
        origin = origin or self.id
        path = path or []
        if not to or to.get("node") in (None, "self", self.id) and not to.get("cap"):
            return {"node": self.id, "via": [], "result": await self.run_local(action, args, origin)}
        if to.get("node"):
            res = await self.rpc(to["node"], action, args, path=path)
            return {"node": res.get("node"), "via": res.get("via", []), "result": res.get("result")}
        caps, _ = self.capabilities()
        cands = [c for c in self.peers.resolve(to["cap"], caps, self.probes.battery, self.id) if c not in path]
        if not cands and hops > 0:
            # Nadie visible la anuncia: pregunta a los pares vivos (alguno puede verla por Tailscale)
            cands = [p.node_id for p in self.peers.alive() if p.node_id not in path]
            relay = True
        else:
            relay = False
        errors = []
        for nid in cands:
            try:
                if nid == self.id:
                    return {"node": self.id, "via": [], "result": await self.run_local(action, args, origin)}
                res = await self.rpc(nid, action, args, to=to, hops=hops - 1 if relay else 0, path=path)
                via = ([nid] if relay else []) + res.get("via", [])
                return {"node": res.get("node"), "via": via, "result": res.get("result")}
            except (RouteError, CryptoError) as e:
                errors.append(str(e))
                self.event("route.fail", f"{action} → {nid}: {e}; probando siguiente")
        raise RouteError(f"ningún nodo pudo ejecutar {action} para {to['cap']}"
                         + (f": {'; '.join(errors)}" if errors else " (nadie la anuncia)"))

    # ---------------- handlers locales ----------------
    async def _h_ping(self, a, o): return {"pong": now_ms()}
    async def _h_info(self, a, o): return self.heartbeat_body()
    async def _h_media_key(self, a, o):
        r = await asyncio.to_thread(sysc.media_key, a.get("action", "play_pause"), a.get("steps", 1))
        self.event("media", f"tecla {a.get('action')} (pedido por {self._name(o)})"); return r
    async def _h_volume(self, a, o): return await asyncio.to_thread(sysc.set_volume, a["level"])
    async def _h_play(self, a, o):
        r = await asyncio.to_thread(sysc.play_url, a["url"], self.cfg.player_cmd or None)
        self.event("media", f"reproduciendo {a.get('title') or a['url'][:60]} (pedido por {self._name(o)})"); return r
    async def _h_stop(self, a, o): return await asyncio.to_thread(sysc.stop_player)
    async def _h_media_list(self, a, o):
        if not a.get("share"):
            return {"shares": self.media.shares_info()}
        return self.media.list(a["share"], a.get("path", ""), o)
    async def _h_clip(self, a, o):
        r = await asyncio.to_thread(sysc.clipboard_set, str(a["text"]), int(a.get("clear_after", self.cfg.clipboard_clear_s)))
        self.event("clipboard", f"portapapeles actualizado por {self._name(o)}"); return r
    async def _h_notify(self, a, o):
        return await asyncio.to_thread(sysc.notify, str(a.get("title", "NexoMesh"))[:120], str(a.get("body", ""))[:500])
    async def _h_tv_key(self, a, o):
        tv = self._tv(a); k = a.get("key")
        if k not in TV_KEYS:
            raise ValueError("tecla de TV inválida")
        return await tv.key(k)
    async def _h_tv_launch(self, a, o): return await self._tv(a).launch(str(a["app"]))
    def _tv(self, a):
        tv = self.tvs.get(a.get("tv")) or (next(iter(self.tvs.values())) if len(self.tvs) == 1 and not a.get("tv") else None)
        if not tv:
            raise ValueError("TV no configurada en este nodo")
        return tv
    async def _h_members(self, a, o): return {"members": self.ks.members(), "revoked": self.ks.revoked()}
    async def _h_vault_sync(self, a, o):
        if not self.vault.unlocked:
            raise VaultLocked("bóveda bloqueada en este nodo")
        give, want = self.vault.diff_against(a["manifest"])
        return {"entries": self.vault.seal_entries(give), "want": want}
    async def _h_vault_push(self, a, o):
        n = self.vault.merge(self.vault.open_entries(a["entries"]))
        if n:
            self.event("vault", f"{n} entradas recibidas de {self._name(o)}")
        return {"merged": n}

    def _name(self, nid: str) -> str:
        if nid == self.id:
            return "este nodo"
        p = self.peers.get(nid)
        return p.name if p else nid

    # ---------------- sincronización ----------------
    async def sync_members(self, nid: str):
        try:
            res = await self.rpc(nid, "members.get", {})
            r = res["result"]
            if self.ks.merge_members(r["members"], r["revoked"]):
                self.event("members", f"lista de miembros actualizada desde {self._name(nid)}")
        except Exception as e:
            log.debug("sync miembros con %s falló: %s", nid, e)

    async def sync_vault(self, nid: str):
        if not self.vault.unlocked:
            return
        try:
            res = (await self.rpc(nid, "vault.sync", {"manifest": self.vault.manifest()}))["result"]
            n = self.vault.merge(self.vault.open_entries(res["entries"]))
            want = set(res.get("want", []))
            give = [dict(self.vault._entries[i]) for i in want if i in self.vault._entries]
            if give:
                await self.rpc(nid, "vault.push", {"entries": self.vault.seal_entries(give)})
            if n or give:
                self.event("vault", f"sincronizado con {self._name(nid)}: ↓{n} ↑{len(give)}")
        except Exception as e:
            self.event("vault.err", f"sincronización con {self._name(nid)} falló: {e}")

    async def sync_vault_all(self):
        for p in self.peers.alive():
            if (p.vault or {}).get("unlocked"):
                await self.sync_vault(p.node_id)

    # ---------------- emparejamiento ----------------
    def open_pairing(self) -> PairingWindow:
        if not self.ks.paired:
            self.ks.create_mesh()
            self.event("mesh", f"Malla nueva creada: {self.ks.mesh_id}")
            if self.cfg.mdns:
                self.disc.start_mdns(self.id, self.ks.mesh_id[:6], self.cfg.http_port)
        ips = [i["ip"] for i in local_ipv4()]
        self.pairing = PairingWindow(ips, self.cfg.http_port)
        self.event("pair", f"Ventana de emparejamiento abierta (120 s), código {self.pairing.pretty_code}")
        return self.pairing

    def handle_pair_join(self, req: dict) -> dict:
        if not self.pairing:
            raise PermissionError("no hay ventana de emparejamiento abierta")
        def welcome(info):
            self.ks.add_member(info["node_id"], b64d(info["pub"]), info.get("name", "?"), info.get("platform", ""))
            self.event("pair", f"{info.get('name')} ({info['node_id']}) se unió a la malla")
            return {"mesh_id": self.ks.mesh_id, "mesh_key": self.ks.d["mesh"]["key"],
                    "members": self.ks.members(), "revoked": self.ks.revoked(), "inviter": self.id}
        return self.pairing.handle_join(req, welcome)

    async def join(self, code: str = "", qr: str = "", wait_s: float = 12) -> dict:
        """Se une a una malla con código (busca la baliza en la LAN) o URI del QR."""
        if qr:
            q = parse_qr(qr); code, pid, hosts, port = q["code"], q["pid"], q["hosts"], q["port"]
        else:
            t_end = time.time() + wait_s
            while not self.pair_beacons and time.time() < t_end:
                await asyncio.sleep(0.5)
            if not self.pair_beacons:
                raise RouteError("no se encontró ningún nodo con emparejamiento abierto en esta red")
            b = max(self.pair_beacons.values(), key=lambda b: b["seen"])
            pid, hosts, port = b["pid"], [b["host"]], b["port"]
        key, req = build_join_request(code, pid, self.id, self.ks.pub, self.ks.name, self.cfg.platform)
        err = None
        for h in [h for h in hosts if h]:
            try:
                r = await self.http.post(f"http://{h}:{port}/pair/join", json=req)
            except httpx.HTTPError as e:
                err = e; continue
            if r.status_code != 200:
                raise RouteError(f"emparejamiento rechazado: {r.json().get('detail', r.text)}")
            w = open_welcome(key, pid, r.json())
            self.ks.join_mesh(w["mesh_id"], w["mesh_key"], w["members"], w["revoked"])
            if self.cfg.mdns:
                self.disc.start_mdns(self.id, self.ks.mesh_id[:6], self.cfg.http_port)
            self.event("pair", f"Unido a la malla {w['mesh_id']} con {len(w['members'])} miembros")
            return {"mesh_id": w["mesh_id"], "members": len(self.ks.members())}
        raise RouteError(f"no se pudo contactar con el anfitrión: {err}")

    # ---------------- foto para la UI ----------------
    def snapshot(self) -> dict:
        caps, details = self.capabilities()
        pw = self.pairing
        return {
            "self": {"node_id": self.id, "name": self.ks.name, "platform": self.cfg.platform,
                     "caps": caps, "details": details, "battery": self.probes.battery,
                     "addrs": local_ipv4(), "paired": self.ks.paired, "mesh_id": self.ks.mesh_id,
                     "audio_devices": self.probes.audio_devices, "udp": self.cfg.udp_port,
                     "http": self.cfg.http_port},
            "peers": [p.public(self.cfg.peer_timeout_s) for p in self.peers.all()],
            "members": {k: {"name": v["name"], "platform": v.get("platform", "")} for k, v in self.ks.members().items()},
            "vault": {"exists": self.vault.exists, "unlocked": self.vault.unlocked},
            "pairing": ({"code": pw.pretty_code, "uri": pw.uri, "ttl": int(pw.expires - time.time()), "used": pw.used}
                        if pw and (pw.open or pw.used) else None),
            "beacons": [{"pid": b["pid"], "name": b["name"], "host": b["host"]} for b in self.pair_beacons.values()],
            "tvs": [t.info() for t in self.tvs.values()],
            "shares": self.media.shares_info(),
            "events": list(self.events)[:40],
        }
