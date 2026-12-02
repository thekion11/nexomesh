"""Prueba de integración: 3 nodos reales (UDP + HTTP) en un mismo proceso.

  python tests/e2e_mesh.py
Escenario: Teléfono A tiene los JBL, la laptop controla, el Teléfono B tiene el reloj.
"""
import asyncio, os, sys, tempfile, time, json
for _st in (sys.stdout, sys.stderr):   # la consola de Windows (cp1252) no admite ✓
    _st.reconfigure(encoding="utf-8", errors="replace")
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import httpx, uvicorn
from nexo_agent.config import Config, MediaShare
from nexo_agent.node import Node
from nexo_agent.app import create_app

H = {"X-Nexo": "1"}
UDP = 47950

async def serve(node, port):
    srv = uvicorn.Server(uvicorn.Config(create_app(node), host="0.0.0.0", port=port, log_level="error"))
    asyncio.create_task(srv.serve())
    while not srv.started:
        await asyncio.sleep(0.05)
    return srv

def mk(tmp, name, port, **kw):
    c = Config(node_name=name, udp_port=UDP, http_port=port, heartbeat_s=1, peer_timeout_s=4,
               mdns=False, data_dir=str(tmp / name), **kw)
    return c

async def wait(pred, t=12, what=""):
    end = time.time() + t
    while time.time() < end:
        if pred():
            return
        await asyncio.sleep(0.2)
    raise AssertionError("timeout esperando: " + what)

async def main():
    tmp = Path(tempfile.mkdtemp())
    music = tmp / "musica"; (music / "rock").mkdir(parents=True)
    (music / "rock" / "cancion.mp3").write_bytes(os.urandom(300_000))
    (tmp / "secreto.txt").write_text("no")

    A = Node(mk(tmp, "TelefonoA", 48101, media_shares=[MediaShare("musica", str(music), max_kbps=800)]),
             fake_bt={"jbl": "JBL Tune 510BT"})
    L = Node(mk(tmp, "Laptop", 48102), fake_bt={})
    B = Node(mk(tmp, "TelefonoB", 48103), extra_caps=["watch.notify:xiaomi"], fake_bt={})
    srvs = {}
    for n, p in ((A, 48101), (L, 48102), (B, 48103)):
        srvs[n.id] = await serve(n, p)
    ua, ul, ub = (f"http://127.0.0.1:{p}" for p in (48101, 48102, 48103))
    c = httpx.AsyncClient(timeout=15, headers=H, trust_env=False)
    ok = lambda m: print("  ✓", m)

    # --- Seguridad de la UI local ---
    r = await c.get(ua + "/api/state", headers={"X-Nexo": ""}); assert r.status_code == 403; ok("API local exige cabecera anti-CSRF")
    r = await c.get(ua + "/api/state", headers={"Host": "evil.example"}); assert r.status_code == 403; ok("Host no local rechazado (DNS rebinding)")

    # --- Emparejamiento: A funda la malla, L y B se unen con el código ---
    code = (await c.post(ua + "/api/pair/open")).json()["code"]
    r = await c.post(ul + "/api/pair/join", json={"code": "AAAAA-AAAAA"}); assert r.status_code == 400, r.text
    ok("código incorrecto rechazado")
    r = await c.post(ul + "/api/pair/join", json={"code": code}); assert r.status_code == 200, r.text
    r = await c.post(ub + "/api/pair/join", json={"code": code}); assert r.status_code == 400; ok("código de un solo uso")
    uri = (await c.post(ul + "/api/pair/open")).json()["uri"]        # L invita a B por QR
    r = await c.post(ub + "/api/pair/join", json={"qr": uri}); assert r.status_code == 200, r.text
    ok(f"emparejados por código y QR; malla {A.ks.mesh_id}")

    await wait(lambda: len(A.peers.alive()) == 2 and len(L.peers.alive()) == 2 and len(B.peers.alive()) == 2, what="descubrimiento")
    await wait(lambda: B.ks.pubkey_of(A.id) is not None and A.ks.members_hash() == B.ks.members_hash(), what="sync miembros")
    ok("descubrimiento UDP + latidos firmados: los 3 nodos se ven")

    # --- Enrutamiento dinámico hacia los JBL ---
    r = (await c.post(ub + "/api/cmd", json={"to": {"cap": "audio.bt:jbl"}, "action": "ping", "args": {}})).json()
    assert r["node"] == A.id, r; ok("orden desde Teléfono B → enrutada a Teléfono A (tiene los JBL)")
    # Los JBL se mueven a la laptop
    A.probes.override = {}; L.probes.override = {"jbl": "Auriculares (JBL Tune 510BT)"}
    await wait(lambda: any("audio.bt:jbl" in p.caps for p in B.peers.alive() if p.node_id == L.id)
               and not any("audio.bt:jbl" in p.caps for p in B.peers.alive() if p.node_id == A.id), what="cambio de JBL")
    r = (await c.post(ub + "/api/cmd", json={"to": {"cap": "audio.bt"}, "action": "ping", "args": {}})).json()
    assert r["node"] == L.id, r; ok("JBL reconectados a la laptop → la misma orden ahora va a la laptop")
    r = (await c.post(ul + "/api/cmd", json={"to": {"cap": "watch.notify"}, "action": "ping", "args": {}})).json()
    assert r["node"] == B.id; ok("notificación de reloj enrutada al nodo con watch.notify (Teléfono B)")
    r = await c.post(ul + "/api/cmd", json={"to": {"cap": "tv:sala"}, "action": "ping", "args": {}})
    assert r.status_code == 400 and "nadie" in r.text or "ningún" in r.text; ok("capacidad inexistente → error claro")

    # --- Seguridad de la malla ---
    env = L._seal({"type": "cmd", "id": "x1", "action": "ping", "args": {}})
    r1 = await c.post(ua + "/mesh/rpc", json=env); r2 = await c.post(ua + "/mesh/rpc", json=env)
    assert r1.status_code == 200 and r2.status_code == 401; ok("anti-replay: sobre repetido rechazado")
    env = L._seal({"type": "cmd", "id": "x2", "action": "ping", "args": {}}); env["ct"] = env["ct"][:-4] + "AAAA"
    assert (await c.post(ua + "/mesh/rpc", json=env)).status_code == 401; ok("sobre manipulado rechazado (firma)")

    # --- Bóveda: misma llave en A y L sincroniza; B con otra llave no ---
    for u, m in ((ua, "llave-maestra-123"), (ul, "llave-maestra-123"), (ub, "otra-llave-distinta")):
        assert (await c.post(u + "/api/vault/create", json={"master": m})).status_code == 200
    e = (await c.post(ua + "/api/vault/entries", json={"type": "wifi", "title": "Casa", "ssid": "Casa-5G",
                                                         "secret": "s3cr3t;:pass", "security": "WPA"})).json()
    await wait(lambda: L.vault.unlocked and any(x["id"] == e["id"] for x in L.vault.list()), what="vault sync")
    got = (await c.get(ul + f"/api/vault/entries/{e['id']}")).json()
    assert got["secret"] == "s3cr3t;:pass"; ok("credencial creada en A aparece descifrada en la laptop")
    await c.post(ul + "/api/vault/entries", json={**got, "secret": "nueva"})
    await wait(lambda: A.vault.get(e["id"])["secret"] == "nueva", what="vault LWW")
    ok("edición en la laptop propagada a A (last-writer-wins)")
    assert not any(x["id"] == e["id"] for x in B.vault.list()); ok("nodo con llave maestra distinta NO recibe secretos")
    r = await c.get(ul + f"/api/vault/wifi-qr/{e['id']}"); assert r.status_code == 200 and b"<svg" in r.content[:200]
    ok("QR Wi-Fi generado")
    await c.post(ua + "/api/vault/lock"); assert (await c.get(ua + "/api/vault/entries")).status_code == 423
    r = await c.post(ua + "/api/vault/unlock", json={"master": "mala-llave-xx"}); assert r.status_code == 400
    ok("bloqueo y llave incorrecta rechazada")

    # --- Multimedia ---
    r = (await c.get(ub + f"/api/media/list?node_id={A.id}&share=musica&path=rock")).json()
    assert r["result"]["files"][0]["name"] == "cancion.mp3"; ok("Teléfono B navega el catálogo de A")
    r = await c.get(ub + f"/api/media/list?node_id={A.id}&share=musica&path=../../")
    assert r.status_code == 400; ok("path traversal bloqueado")
    url = A.media.mint_url(ua, A.id, "musica", "rock/cancion.mp3", L.id)
    async with httpx.AsyncClient(trust_env=False) as raw:
        r = await raw.get(url, headers={"Range": "bytes=0-99"}); assert r.status_code == 206 and len(r.content) == 100
        ok("streaming con Range (206)")
        t0 = time.time(); r = await raw.get(url); dt = time.time() - t0
        assert len(r.content) == 300_000 and dt > 2.4, dt
        ok(f"límite de bitrate: 300 KB a 800 kbps en {dt:.1f}s (~{300_000*8/dt/1000:.0f} kbps)")
        assert (await raw.get(url.replace("t=", "t=1"))).status_code == 401; ok("token alterado → 401")
    # Reproducir en "quien tenga los JBL" (la laptop) un archivo de A: la laptop recibe la URL firmada
    L.cfg.player_cmd = ["true"]
    r = (await c.post(ub + "/api/media/play", json={"owner": A.id, "share": "musica", "path": "rock/cancion.mp3",
                                                    "to": {"cap": "audio.bt:jbl"}})).json()
    assert r["node"] == L.id; ok("▶ desde Teléfono B: archivo de A reproducido en la laptop (puente JBL)")

    # --- Failover: ambos tienen JBL (multipoint); el preferido cae sin avisar ---
    L.probes.poll_once = lambda: None
    L.probes.battery = {"pct": 30, "plugged": False}          # laptop con poca batería → menos puntos
    A.probes.override = {"jbl": "JBL Tune 510BT"}
    await wait(lambda: B.peers.resolve("audio.bt:jbl", [], None, B.id)[:1] == [A.id], what="A preferido")
    srvs[A.id].should_exit = True                               # A se apaga (cae su HTTP y sus latidos)
    await asyncio.sleep(0.6)
    assert B.peers.get(A.id).alive(4), "A aún figura vivo (latido reciente)"
    r = (await c.post(ub + "/api/cmd", json={"to": {"cap": "audio.bt:jbl"}, "action": "ping", "args": {}})).json()
    assert r["node"] == L.id, r; ok("failover: A no responde → la orden se reintenta en la laptop")
    await wait(lambda: not B.peers.get(A.id).alive(4), what="A caducado")
    ok("A marcado caído tras perder latidos")
    print("\n  Todo OK ✔", flush=True)
    sys.stdout.flush(); sys.stderr.flush()
    os._exit(0)

asyncio.run(main())
