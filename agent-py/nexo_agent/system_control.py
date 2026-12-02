"""Control del sistema local: teclas multimedia, volumen, portapapeles, reproductor, avisos."""
import os, shutil, subprocess, sys, threading, webbrowser
from .probes import _run, _NO_WINDOW

MEDIA_ACTIONS = ("play_pause", "next", "prev", "stop", "vol_up", "vol_down", "mute")

# ---------- Windows: teclas virtuales ----------
_VK = {"play_pause": 0xB3, "next": 0xB0, "prev": 0xB1, "stop": 0xB2,
       "vol_up": 0xAF, "vol_down": 0xAE, "mute": 0xAD}

def _win_key(vk: int, times: int = 1):
    import ctypes
    u32 = ctypes.windll.user32
    for _ in range(times):
        u32.keybd_event(vk, 0, 0x1, 0)        # KEYEVENTF_EXTENDEDKEY
        u32.keybd_event(vk, 0, 0x1 | 0x2, 0)  # + KEYEVENTF_KEYUP

def media_key(action: str, steps: int = 1) -> dict:
    if action not in MEDIA_ACTIONS:
        raise ValueError(f"acción desconocida: {action}")
    steps = max(1, min(int(steps), 25))
    if sys.platform == "win32":
        _win_key(_VK[action], steps if action.startswith("vol_") else 1)
    elif sys.platform == "darwin":
        osa = {"play_pause": 'tell application "Music" to playpause',
               "next": 'tell application "Music" to next track',
               "prev": 'tell application "Music" to previous track',
               "stop": 'tell application "Music" to pause',
               "vol_up": f"set volume output volume ((output volume of (get volume settings)) + {6*steps})",
               "vol_down": f"set volume output volume ((output volume of (get volume settings)) - {6*steps})",
               "mute": "set volume output muted not (output muted of (get volume settings))"}[action]
        _run(["osascript", "-e", osa])
    else:
        if action.startswith("vol_") or action == "mute":
            if action == "mute":
                _run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"])
            else:
                sign = "+" if action == "vol_up" else "-"
                _run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{sign}{5*steps}%"])
        else:
            cmd = {"play_pause": "play-pause", "next": "next", "prev": "previous", "stop": "stop"}[action]
            _run(["playerctl", cmd])
    return {"ok": True, "action": action}

def set_volume(level: int) -> dict:
    level = max(0, min(100, int(level)))
    if sys.platform == "win32":
        try:  # pycaw es opcional (pip install pycaw)
            from pycaw.pycaw import AudioUtilities
            AudioUtilities.GetSpeakers().EndpointVolume.SetMasterVolumeLevelScalar(level / 100, None)
            return {"ok": True, "level": level}
        except Exception:
            _win_key(_VK["vol_down"], 50)          # fallback: bajar a 0 y subir en pasos de 2 %
            _win_key(_VK["vol_up"], level // 2)
            return {"ok": True, "level": level, "approx": True}
    if sys.platform == "darwin":
        _run(["osascript", "-e", f"set volume output volume {level}"])
    else:
        _run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{level}%"])
    return {"ok": True, "level": level}

# ---------- Portapapeles ----------
_clear_timer: threading.Timer | None = None

def _win_clipboard(text: str | None = None) -> str | None:
    """Escribe (text != None) o lee el portapapeles con la API Win32 (CF_UNICODETEXT)."""
    import ctypes, time
    from ctypes import wintypes
    u32, k32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    u32.OpenClipboard.argtypes = [wintypes.HWND]; u32.OpenClipboard.restype = wintypes.BOOL
    u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]; u32.SetClipboardData.restype = wintypes.HANDLE
    u32.GetClipboardData.argtypes = [wintypes.UINT]; u32.GetClipboardData.restype = wintypes.HANDLE
    k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]; k32.GlobalAlloc.restype = wintypes.HGLOBAL
    k32.GlobalLock.argtypes = [wintypes.HGLOBAL]; k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    CF_UNICODETEXT, GMEM_MOVEABLE = 13, 0x0002
    for _ in range(10):                        # otro programa puede tenerlo abierto un instante
        if u32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        raise RuntimeError("no se pudo abrir el portapapeles")
    try:
        if text is None:
            h = u32.GetClipboardData(CF_UNICODETEXT)
            if not h:
                return ""
            ptr = k32.GlobalLock(h)
            try:
                return ctypes.wstring_at(ptr)
            finally:
                k32.GlobalUnlock(h)
        u32.EmptyClipboard()
        if text:
            buf = ctypes.create_unicode_buffer(text)
            size = ctypes.sizeof(buf)
            h = k32.GlobalAlloc(GMEM_MOVEABLE, size)
            ptr = k32.GlobalLock(h)
            ctypes.memmove(ptr, buf, size)
            k32.GlobalUnlock(h)
            if not u32.SetClipboardData(CF_UNICODETEXT, h):
                raise RuntimeError("SetClipboardData falló")
        return None
    finally:
        u32.CloseClipboard()

def _clip_write(text: str):
    if sys.platform == "win32":
        _win_clipboard(text)
    elif sys.platform == "darwin":
        subprocess.run(["pbcopy"], input=text, text=True, timeout=5)
    else:
        for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "-ib"]):
            if shutil.which(cmd[0]):
                subprocess.run(cmd, input=text, text=True, timeout=5)
                return
        raise RuntimeError("no hay herramienta de portapapeles (wl-copy/xclip/xsel)")

def clipboard_set(text: str, clear_after: int = 0) -> dict:
    global _clear_timer
    _clip_write(text)
    if _clear_timer:
        _clear_timer.cancel()
    if clear_after > 0:
        _clear_timer = threading.Timer(clear_after, lambda: _clip_write(""))
        _clear_timer.daemon = True
        _clear_timer.start()
    return {"ok": True, "clear_after": clear_after}

# ---------- Reproductor ----------
_player: subprocess.Popen | None = None

def play_url(url: str, player_cmd: list[str] | None = None) -> dict:
    """Reproduce un stream HTTP en este nodo (el que tiene los JBL)."""
    global _player
    if not url.startswith(("http://", "https://")):
        raise ValueError("solo URLs http(s)")
    if _player and _player.poll() is None:
        _player.terminate()
    cmd = player_cmd or find_player()
    if cmd:
        _player = subprocess.Popen([*cmd, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=_NO_WINDOW)
        return {"ok": True, "player": cmd[0]}
    webbrowser.open(url)  # último recurso: el navegador por defecto
    return {"ok": True, "player": "browser"}

def find_player() -> list[str] | None:
    for c, a in (("mpv", ["--no-video", "--force-window=no"]), ("vlc", ["--play-and-exit"]),
                 ("ffplay", ["-nodisp", "-autoexit", "-loglevel", "quiet"])):
        if shutil.which(c):
            return [c, *a]
    if sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")):
            vlc = os.path.join(base, "VideoLAN", "VLC", "vlc.exe")
            if base and os.path.exists(vlc):
                return [vlc, "--play-and-exit", "--qt-start-minimized"]
    return None

def stop_player() -> dict:
    if _player and _player.poll() is None:
        _player.terminate()
    return {"ok": True}

# ---------- Notificación local ----------
def notify(title: str, body: str) -> dict:
    if sys.platform == "win32":
        t = ("NexoMesh · " + title).replace("'", "''"); b = body.replace("'", "''")
        ps = ("[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]|Out-Null;"
              "$x=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent(1);"
              f"$t=$x.GetElementsByTagName('text');$t[0].AppendChild($x.CreateTextNode('{t}'))|Out-Null;"
              f"$t[1].AppendChild($x.CreateTextNode('{b}'))|Out-Null;"
              "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe').Show("
              "[Windows.UI.Notifications.ToastNotification]::new($x))")
        _run(["powershell", "-NoProfile", "-Command", ps])
    elif sys.platform == "darwin":
        _run(["osascript", "-e", f'display notification {body!r} with title {title!r}'])
    elif shutil.which("notify-send"):
        _run(["notify-send", title, body])
    return {"ok": True}

# ---------- Wi-Fi actual (Windows) ----------
def current_wifi() -> dict | None:
    """Devuelve SSID y clave de la red Wi-Fi actual para guardarla en la bóveda."""
    if sys.platform != "win32":
        return None
    import re
    out = _run(["netsh", "wlan", "show", "interfaces"])
    m = re.search(r"^\s*SSID\s*:\s*(.+)$", out, re.M)
    if not m:
        return None
    ssid = m.group(1).strip()
    prof = _run(["netsh", "wlan", "show", "profile", f"name={ssid}", "key=clear"])
    k = re.search(r"(?:Key Content|Contenido de la clave)\s*:\s*(.+)", prof)
    a = re.search(r"(?:Authentication|Autenticación)\s*:\s*(.+)", prof)
    return {"ssid": ssid, "secret": k.group(1).strip() if k else "",
            "security": "WPA" if not a or "WPA" in a.group(1) else a.group(1).strip()}
