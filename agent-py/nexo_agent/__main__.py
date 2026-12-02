"""CLI: python -m nexo_agent [run|join|status] ..."""
import argparse, asyncio, json, logging, sys
from pathlib import Path

def main():
    ap = argparse.ArgumentParser(prog="nexo_agent", description="NexoMesh — Agente Nodal")
    ap.add_argument("--data", type=Path, help="directorio de datos (por defecto %%APPDATA%%/NexoMesh)")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run", help="arranca el agente (por defecto)")
    r.add_argument("--name"); r.add_argument("--http-port", type=int); r.add_argument("--udp-port", type=int)
    r.add_argument("--peer", action="append", default=[], help="IP estática/Tailscale de otro nodo (repetible)")
    r.add_argument("--cap", action="append", default=[], help="capacidad extra (pruebas), p.ej. watch.notify:xiaomi")
    r.add_argument("--fake-bt", help="simula audífonos conectados: alias=Nombre (pruebas)")
    r.add_argument("--no-browser", action="store_true")
    sub.add_parser("status", help="muestra identidad y malla")
    sub.add_parser("diag", help="diagnóstico del equipo (genera diagnostico.txt)")
    t = sub.add_parser("tv", help="asistente: busca la Android TV y la añade a la configuración")
    t.add_argument("--host"); t.add_argument("--alias", default="sala")
    a = ap.parse_args()
    for st in (sys.stdout, sys.stderr):
        try:
            st.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    from .config import Config
    cfg = Config.load(a.data)

    if a.cmd == "diag":
        from .diag import run_diag
        run_diag(cfg); return
    if a.cmd == "tv":
        from .diag import run_tv_setup
        run_tv_setup(cfg, a.host, a.alias); return
    if a.cmd == "status":
        from .keystore import KeyStore
        ks = KeyStore(cfg.dir / "node.key", cfg.node_name)
        print(json.dumps({"node_id": ks.node_id, "name": ks.name, "mesh": ks.mesh_id,
                          "members": {k: v["name"] for k, v in ks.members().items()},
                          "data_dir": str(cfg.dir)}, indent=2, ensure_ascii=False))
        return

    if getattr(a, "name", None): cfg.node_name = a.name
    if getattr(a, "http_port", None): cfg.http_port = a.http_port
    if getattr(a, "udp_port", None): cfg.udp_port = a.udp_port
    cfg.static_peers += getattr(a, "peer", [])
    fake = None
    if getattr(a, "fake_bt", None):
        k, _, v = a.fake_bt.partition("="); fake = {k.lower(): v or k}

    import uvicorn
    from .node import Node
    from .app import create_app
    node = Node(cfg, extra_caps=getattr(a, "cap", []), fake_bt=fake)
    app = create_app(node)
    url = f"http://127.0.0.1:{cfg.http_port}/"
    print(f"\n  NexoMesh · nodo {node.ks.name} ({node.id})\n  UI local: {url}\n  Datos:    {cfg.dir}\n")
    if not getattr(a, "no_browser", False) and sys.stdout.isatty():
        import threading, webbrowser
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=cfg.bind, port=cfg.http_port, log_level="warning")

if __name__ == "__main__":
    main()
