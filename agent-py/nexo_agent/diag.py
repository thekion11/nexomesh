"""Diagnóstico y asistentes de configuración para el equipo real.

  python -m nexo_agent diag   → comprueba cada pieza y guarda diagnostico.txt
  python -m nexo_agent tv     → busca la Android TV, prepara adb y la añade a config.json

El informe NO incluye contraseñas ni claves: se puede compartir.
"""
from __future__ import annotations
import asyncio, io, ipaddress, json, os, platform, socket, sys, time, zipfile
from pathlib import Path

OK, BAD, WARN = "✓", "✗", "⚠"

class Report:
    def __init__(self):
        self.lines: list[str] = []
        self.summary: list[tuple[str, str, str]] = []
    def section(self, t): self._p(f"\n== {t} ==")
    def info(self, m): self._p(f"   {m}")
    def check(self, status, name, detail=""):
        self.summary.append((status, name, detail)); self._p(f" {status} {name}" + (f": {detail}" if detail else ""))
    def _p(self, m):
        print(m); self.lines.append(m)

INTERACTIVE = sys.stdin.isatty()

def ask(q: str, default=True) -> bool:
    if not INTERACTIVE:
        return default
    a = input(f"   ? {q} [{'S/n' if default else 's/N'}] ").strip().lower()
    return default if not a else a.startswith("s") or a.startswith("y")


# ---------------- búsqueda de Android TV (ADB puerto 5555) ----------------
def lan_hosts() -> list[str]:
    from .util import local_ipv4
    hosts = []
    for i in local_ipv4():
        if i["tailscale"]:
            continue
        net = ipaddress.ip_network(f"{i['ip']}/24", strict=False)   # solo el /24 propio: rápido
        hosts += [str(h) for h in net.hosts() if str(h) != i["ip"]]
    return list(dict.fromkeys(hosts))

async def scan_port(port: int = 5555, timeout: float = 0.6) -> list[str]:
    sem = asyncio.Semaphore(128)
    async def probe(h):
        async with sem:
            try:
                _, w = await asyncio.wait_for(asyncio.open_connection(h, port), timeout)
                w.close()
                return h
            except (OSError, asyncio.TimeoutError):
                return None
    return [h for h in await asyncio.gather(*(probe(h) for h in lan_hosts())) if h]

def download_adb(data_dir: Path) -> str:
    import urllib.request
    osname = {"win32": "windows", "darwin": "darwin"}.get(sys.platform, "linux")
    url = f"https://dl.google.com/android/repository/platform-tools-latest-{osname}.zip"
    print(f"   Descargando Android platform-tools oficial de Google…\n   {url}")
    data = urllib.request.urlopen(url, timeout=60).read()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extractall(data_dir)                      # crea data_dir/platform-tools/
    exe = data_dir / "platform-tools" / ("adb.exe" if sys.platform == "win32" else "adb")
    if sys.platform != "win32":
        os.chmod(exe, 0o755)
    return str(exe)


# ---------------- diagnóstico ----------------
def run_diag(cfg) -> Path:
    from . import __version__
    from .util import local_ipv4
    from .probes import connected_audio_devices, battery, _run
    from . import system_control as sysc
    from .modules.tv import adb_path
    r = Report()
    win = sys.platform == "win32"

    r.section("Sistema")
    r.info(f"NexoMesh {__version__} · Python {platform.python_version()} · {platform.platform()}")
    r.info(f"Datos: {cfg.dir}")
    if sys.version_info < (3, 10):
        r.check(BAD, "Python", "se necesita 3.10 o superior")

    r.section("Red")
    ifs = local_ipv4()
    for i in ifs:
        r.info(f"{i['if']}: {i['ip']} broadcast={i['broadcast']}{' (Tailscale)' if i['tailscale'] else ''}")
    lan = [i for i in ifs if not i["tailscale"]]
    r.check(OK if lan else BAD, "Interfaz de red local", f"{len(lan)} activa(s)" if lan else "sin Wi-Fi/Ethernet")
    r.check(OK if any(i["tailscale"] for i in ifs) else WARN, "Tailscale",
            "detectado" if any(i["tailscale"] for i in ifs) else "no instalado (solo hace falta para uso a distancia)")
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.bind(("0.0.0.0", cfg.udp_port))
        s.sendto(b'{"diag":1}', ("255.255.255.255", cfg.udp_port))
        s.close()
        r.check(OK, f"UDP {cfg.udp_port}", "se puede abrir y emitir broadcast")
    except OSError as e:
        r.check(WARN, f"UDP {cfg.udp_port}", f"ocupado ({e}); ¿el agente ya está en marcha?")
    if win:
        out = _run(["netsh", "advfirewall", "firewall", "show", "rule", "name=all", "dir=in"], timeout=15)
        has = "NexoMesh" in out
        r.check(OK if has else WARN, "Firewall de Windows",
                "reglas NexoMesh presentes" if has else "sin reglas: acepta el aviso al arrancar o ejecuta tools\\windows-setup.ps1")

    r.section("Protección de claves")
    try:
        from .keystore import protect, unprotect
        blob = protect(b"prueba-nexomesh")
        assert unprotect(blob) == b"prueba-nexomesh"
        r.check(OK, "DPAPI" if win else "Almacén local", "cifrado ligado a tu usuario de Windows" if win else "chmod 600")
    except Exception as e:
        r.check(BAD, "DPAPI", repr(e))

    r.section("Audio y Bluetooth")
    if win:
        raw = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                    "Get-PnpDevice -Class AudioEndpoint | Select-Object FriendlyName,Status,Present | ConvertTo-Json -Compress"])
        try:
            eps = json.loads(raw) if raw.strip() else []
            eps = [eps] if isinstance(eps, dict) else eps
            for e in eps:
                r.info(f"endpoint: {e.get('FriendlyName')} · Status={e.get('Status')} · Present={e.get('Present')}")
        except json.JSONDecodeError:
            r.info("no se pudo listar endpoints: " + raw[:200])
    devs = connected_audio_devices()
    for d in devs:
        r.info(f"activo: {d}")
    pats = [p.lower() for p in cfg.bt_audio_patterns]
    hit = [d for d in devs if any(p in d.lower() for p in pats)]
    r.check(OK if hit else WARN, f"Audífonos {cfg.bt_audio_patterns}",
            f"detectados: {hit}" if hit else "no detectados ahora (¿están conectados a ESTE equipo?)")
    b = battery()
    r.check(OK, "Batería", f"{b['pct']}% {'enchufado' if b['plugged'] else 'con batería'}" if b else "sin sensor (sobremesa)")

    r.section("Portapapeles")
    probe = "NexoMesh ñandú €42 ✓"
    try:
        if win:
            prev = sysc._win_clipboard()
            sysc._clip_write(probe)
            back = sysc._win_clipboard()
            sysc._clip_write(prev or "")
            r.check(OK if back == probe else BAD, "Escritura Unicode", "correcta" if back == probe else f"leído {back!r}")
        else:
            sysc._clip_write(probe); r.check(OK, "Portapapeles", "escrito (lectura no verificada en este SO)")
    except Exception as e:
        r.check(BAD, "Portapapeles", repr(e))

    r.section("Control multimedia y avisos")
    if not INTERACTIVE:
        r.check(WARN, "Teclas multimedia y notificaciones", "no comprobado (ejecuta el diagnóstico en una consola)")
    elif ask("¿Probar teclas multimedia? (subirá y luego bajará el volumen 2 pasos)"):
        try:
            sysc.media_key("vol_up", 2); time.sleep(1.2); sysc.media_key("vol_down", 2)
            seen = ask("¿Viste cambiar el indicador de volumen de Windows?")
            r.check(OK if seen else BAD, "Teclas multimedia", "funcionan" if seen else "no se apreció el cambio")
        except Exception as e:
            r.check(BAD, "Teclas multimedia", repr(e))
    try:
        from pycaw.pycaw import AudioUtilities  # noqa: F401
        r.check(OK, "pycaw", "volumen absoluto exacto disponible")
    except Exception:
        r.check(WARN, "pycaw", "no instalado: el volumen absoluto será aproximado (pip install pycaw)")
    if INTERACTIVE and ask("¿Probar notificación de escritorio?"):
        sysc.notify("Diagnóstico", "Si ves esto, las notificaciones funcionan")
        seen = ask("¿Apareció la notificación?")
        r.check(OK if seen else BAD, "Notificaciones", "funcionan" if seen else "no apareció (¿modo No molestar?)")
    pl = sysc.find_player()
    r.check(OK if pl else WARN, "Reproductor", pl[0] if pl else "ni mpv ni VLC: se usará el navegador (instala VLC para mejor resultado)")

    r.section("Wi-Fi (para la bóveda)")
    if win:
        try:
            w = sysc.current_wifi()
            if w:
                r.check(OK if w["secret"] else WARN, "Wi-Fi actual",
                        f"SSID «{w['ssid']}», clave {'legible' if w['secret'] else 'no legible (requiere admin o red empresarial)'}")
            else:
                r.check(WARN, "Wi-Fi actual", "no conectado por Wi-Fi")
        except Exception as e:
            r.check(BAD, "Wi-Fi actual", repr(e))

    r.section("Smart TV (Android TV)")
    adb = adb_path(cfg.dir)
    r.check(OK if adb else WARN, "adb", adb or "no encontrado: `python -m nexo_agent tv` lo descarga")
    found = asyncio.run(scan_port())
    r.check(OK if found else WARN, "Dispositivos con ADB en red (puerto 5555)",
            ", ".join(found) if found else "ninguno: activa en la TV Opciones de desarrollador → Depuración por red/ADB")
    if cfg.tvs:
        r.info("configuradas: " + ", ".join(f"{t.alias}={t.host}" for t in cfg.tvs))

    r.section("Resumen")
    for st, n, d in r.summary:
        if st != OK:
            r.info(f"{st} {n}: {d}")
    bad = sum(1 for s, *_ in r.summary if s == BAD)
    r.info(f"{sum(1 for s, *_ in r.summary if s == OK)} OK · "
           f"{sum(1 for s, *_ in r.summary if s == WARN)} avisos · {bad} fallos")
    out = cfg.dir / "diagnostico.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(r.lines), encoding="utf-8")
    print(f"\n   Informe guardado en: {out}\n   (no contiene contraseñas; puedes compartirlo)")
    return out


# ---------------- asistente de TV ----------------
def run_tv_setup(cfg, host: str | None = None, alias: str = "sala"):
    from .config import TVConfig
    from .modules.tv import adb_path, AndroidTV
    print("\n== Asistente Android TV (MasterG, Google TV, etc.) ==")
    print("   En la TV: Ajustes → Preferencias del dispositivo → Información → pulsa 7 veces «Compilación».")
    print("   Luego: Opciones de desarrollador → activa «Depuración USB» y «Depuración por red» (o ADB por red).\n")
    adb = adb_path(cfg.dir)
    if not adb:
        if not ask("No hay adb. ¿Descargar Android platform-tools oficial de Google (≈7 MB)?"):
            return print("   Cancelado.")
        adb = download_adb(cfg.dir)
    print(f"   adb: {adb}")
    if not host:
        print("   Buscando TVs en la red…")
        found = asyncio.run(scan_port())
        if not found:
            return print("   ✗ No se encontró nada con el puerto 5555 abierto. Revisa los pasos de arriba y que la TV\n"
                         "     esté en la MISMA red. También puedes indicar la IP: python -m nexo_agent tv --host 192.168.x.x")
        print("   Encontrados: " + ", ".join(found))
        host = found[0] if len(found) == 1 or not sys.stdin.isatty() else (
            input(f"   IP de la TV [{found[0]}]: ").strip() or found[0])
    tv = AndroidTV(alias, host, 5555, cfg.dir)

    async def connect():
        print(f"   Conectando a {host}:5555 … si la TV muestra «¿Permitir depuración?», marca «Permitir siempre».")
        for i in range(6):
            try:
                await tv._ensure()
                return True
            except RuntimeError as e:
                print(f"   … {e}" if i == 0 or "autorizado" not in str(e) else "   … esperando que aceptes en la TV")
                await asyncio.sleep(5)
        return False
    if not asyncio.run(connect()):
        return print("   ✗ No se pudo autorizar. Vuelve a ejecutar el asistente tras aceptar en la TV.")
    print("   ✓ Conectado.")
    if ask("¿Enviar tecla «Inicio» a la TV para probar?"):
        asyncio.run(tv.key("home"))
        print("   ✓ Enviado. ¿La TV fue a la pantalla de inicio? Si sí, todo listo.")
    cfg.tvs = [t for t in cfg.tvs if t.alias != alias] + [TVConfig(alias=alias, kind="androidtv", host=host, port=5555)]
    cfg.save()
    print(f"   ✓ Guardada como «{alias}» en {cfg.dir / 'config.json'}. Reinicia el agente para verla en la pestaña TV.")
    print("   Consejo: reserva la IP de la TV no es posible sin router; si cambia, repite este asistente.")
