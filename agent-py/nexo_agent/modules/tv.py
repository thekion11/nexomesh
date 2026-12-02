"""Control de Smart TV por IP local.

Controladores incluidos:
  * androidtv : Android TV / Google TV / Fire TV vía ADB por red (activa "Depuración por red"
                en Opciones de desarrollador de la TV; requiere `adb` en el PATH).
  * samsung   : Samsung Tizen vía WebSocket (puerto 8001 ws / 8002 wss con token).
Añade más (LG webOS, Roku ECP...) subclasificando TVDriver.
"""
import asyncio, base64, json, os, shutil, ssl, subprocess, sys
from pathlib import Path

def adb_path(data_dir: Path | None = None) -> str | None:
    """adb del PATH, el descargado por `nexo_agent tv` o el del SDK de Android Studio."""
    exe = "adb.exe" if sys.platform == "win32" else "adb"
    cands = [shutil.which("adb")]
    if data_dir:
        cands.append(str(data_dir / "platform-tools" / exe))
    if sys.platform == "win32":
        cands.append(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk", "platform-tools", exe))
    return next((c for c in cands if c and os.path.exists(c)), None)

KEYS = ("power", "home", "back", "up", "down", "left", "right", "ok", "vol_up", "vol_down",
        "mute", "play_pause", "next", "prev", "ch_up", "ch_down", "menu", "input")

class TVDriver:
    kind = "base"
    def __init__(self, alias: str, host: str, port: int, data_dir: Path):
        self.alias, self.host, self.port, self.data_dir = alias, host, port, data_dir
    async def key(self, key: str) -> dict: raise NotImplementedError
    async def launch(self, app: str) -> dict: raise NotImplementedError
    def info(self) -> dict: return {"alias": self.alias, "kind": self.kind, "host": self.host}


class AndroidTV(TVDriver):
    kind = "androidtv"
    MAP = {"power": "KEYCODE_POWER", "home": "KEYCODE_HOME", "back": "KEYCODE_BACK",
           "up": "KEYCODE_DPAD_UP", "down": "KEYCODE_DPAD_DOWN", "left": "KEYCODE_DPAD_LEFT",
           "right": "KEYCODE_DPAD_RIGHT", "ok": "KEYCODE_DPAD_CENTER", "vol_up": "KEYCODE_VOLUME_UP",
           "vol_down": "KEYCODE_VOLUME_DOWN", "mute": "KEYCODE_VOLUME_MUTE",
           "play_pause": "KEYCODE_MEDIA_PLAY_PAUSE", "next": "KEYCODE_MEDIA_NEXT",
           "prev": "KEYCODE_MEDIA_PREVIOUS", "ch_up": "KEYCODE_CHANNEL_UP",
           "ch_down": "KEYCODE_CHANNEL_DOWN", "menu": "KEYCODE_MENU", "input": "KEYCODE_TV_INPUT"}
    APPS = {"youtube": "com.google.android.youtube.tv", "netflix": "com.netflix.ninja",
            "spotify": "com.spotify.tv.android", "prime": "com.amazon.amazonvideo.livingroom"}

    @property
    def serial(self): return f"{self.host}:{self.port or 5555}"

    async def _adb(self, *args, timeout=8) -> str:
        adb = adb_path(self.data_dir)
        if not adb:
            raise RuntimeError("falta adb: ejecuta `python -m nexo_agent tv` para descargarlo y configurar la TV")
        def run():
            r = subprocess.run([adb, *args], capture_output=True, text=True, timeout=timeout,
                               creationflags=0x08000000 if sys.platform == "win32" else 0)
            return (r.stdout or "") + (r.stderr or "")
        return await asyncio.to_thread(run)

    async def _ensure(self):
        out = await self._adb("connect", self.serial)
        if "unauthorized" in (await self._adb("-s", self.serial, "get-state")).lower():
            raise RuntimeError("la TV no ha autorizado este equipo: acepta el diálogo «¿Permitir depuración?» en la TV")
        if "unable" in out.lower() or "failed" in out.lower():
            raise RuntimeError(f"ADB no conecta con {self.serial}: {out.strip()} "
                               "(acepta el diálogo de depuración en la TV la primera vez)")

    async def key(self, key: str) -> dict:
        code = self.MAP.get(key)
        if not code:
            raise ValueError(f"tecla no soportada: {key}")
        await self._ensure()
        await self._adb("-s", self.serial, "shell", "input", "keyevent", code)
        return {"ok": True, "tv": self.alias, "key": key}

    async def launch(self, app: str) -> dict:
        pkg = self.APPS.get(app, app)
        if not all(c.isalnum() or c in "._" for c in pkg):
            raise ValueError("paquete inválido")
        await self._ensure()
        await self._adb("-s", self.serial, "shell", "monkey", "-p", pkg,
                        "-c", "android.intent.category.LEANBACK_LAUNCHER", "1")
        return {"ok": True, "tv": self.alias, "app": pkg}


class SamsungTV(TVDriver):
    kind = "samsung"
    MAP = {"power": "KEY_POWER", "home": "KEY_HOME", "back": "KEY_RETURN", "up": "KEY_UP",
           "down": "KEY_DOWN", "left": "KEY_LEFT", "right": "KEY_RIGHT", "ok": "KEY_ENTER",
           "vol_up": "KEY_VOLUP", "vol_down": "KEY_VOLDOWN", "mute": "KEY_MUTE",
           "play_pause": "KEY_PLAY", "next": "KEY_FF", "prev": "KEY_REWIND", "ch_up": "KEY_CHUP",
           "ch_down": "KEY_CHDOWN", "menu": "KEY_MENU", "input": "KEY_SOURCE"}
    APPS = {"youtube": "111299001912", "netflix": "11101200001", "spotify": "3201606009684",
            "prime": "3201512006785"}

    def _token_file(self) -> Path: return self.data_dir / f"tv_{self.alias}.token"

    async def _send(self, payload: dict):
        import websockets
        name = base64.b64encode(b"NexoMesh").decode()
        port = self.port or 8002
        scheme = "wss" if port == 8002 else "ws"
        tok = self._token_file().read_text().strip() if self._token_file().exists() else ""
        url = f"{scheme}://{self.host}:{port}/api/v2/channels/samsung.remote.control?name={name}"
        if tok:
            url += f"&token={tok}"
        ctx = None
        if scheme == "wss":  # la TV usa un certificado autofirmado
            ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
        async with websockets.connect(url, ssl=ctx, open_timeout=6) as ws:
            hello = json.loads(await asyncio.wait_for(ws.recv(), 30))  # 1ª vez: acepta en la TV
            if hello.get("event") != "ms.channel.connect":
                raise RuntimeError(f"la TV rechazó la conexión: {hello.get('event')}")
            new_tok = (hello.get("data") or {}).get("token")
            if new_tok:
                self._token_file().write_text(str(new_tok))
            await ws.send(json.dumps(payload))
            await asyncio.sleep(0.2)

    async def key(self, key: str) -> dict:
        code = self.MAP.get(key)
        if not code:
            raise ValueError(f"tecla no soportada: {key}")
        await self._send({"method": "ms.remote.control", "params": {
            "Cmd": "Click", "DataOfCmd": code, "Option": "false", "TypeOfRemote": "SendRemoteKey"}})
        return {"ok": True, "tv": self.alias, "key": key}

    async def launch(self, app: str) -> dict:
        await self._send({"method": "ms.channel.emit", "params": {"event": "ed.apps.launch", "to": "host",
                          "data": {"appId": self.APPS.get(app, app), "action_type": "DEEP_LINK"}}})
        return {"ok": True, "tv": self.alias, "app": app}


TV_DRIVERS: dict[str, type[TVDriver]] = {"androidtv": AndroidTV, "samsung": SamsungTV}

def build_tvs(cfgs, data_dir: Path) -> dict[str, TVDriver]:
    out = {}
    for c in cfgs:
        drv = TV_DRIVERS.get(c.kind)
        if drv:
            out[c.alias] = drv(c.alias, c.host, c.port, data_dir)
    return out
