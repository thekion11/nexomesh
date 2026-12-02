"""Sondas de capacidades: audio Bluetooth conectado (JBL), batería, etc.

Se ejecutan en un hilo cada pocos segundos; el latido publica la última foto.
"""
import json, re, shutil, subprocess, sys, threading, time
import psutil

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

def _run(cmd: list[str], timeout=6) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              creationflags=_NO_WINDOW).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""

def connected_audio_devices() -> list[str]:
    """Nombres de dispositivos de audio activos (incluye Bluetooth conectados)."""
    if sys.platform == "win32":
        # Los endpoints de audio BT solo están 'Present' + 'OK' mientras el dispositivo está conectado.
        ps = ("Get-PnpDevice -Class AudioEndpoint -PresentOnly -Status OK -ErrorAction SilentlyContinue"
              " | Select-Object -ExpandProperty FriendlyName | ConvertTo-Json -Compress")
        out = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps]).strip()
        if not out:
            return []
        try:
            v = json.loads(out)
            return [v] if isinstance(v, str) else list(v)
        except json.JSONDecodeError:
            return []
    if sys.platform == "darwin":
        out = _run(["system_profiler", "SPBluetoothDataType", "-json"])
        try:
            data = json.loads(out)["SPBluetoothDataType"][0]
            return [list(d.keys())[0] for d in data.get("device_connected", [])]
        except (json.JSONDecodeError, KeyError, IndexError):
            return []
    names = []
    if shutil.which("bluetoothctl"):
        for line in _run(["bluetoothctl", "devices", "Connected"]).splitlines():
            m = re.match(r"Device \S+ (.+)", line.strip())
            if m:
                names.append(m.group(1))
    if shutil.which("pactl"):
        for line in _run(["pactl", "list", "sinks"]).splitlines():
            if "Description:" in line:
                names.append(line.split("Description:", 1)[1].strip())
    return names

def battery() -> dict | None:
    try:
        b = psutil.sensors_battery()
    except Exception:
        b = None
    if b is None:
        return None  # equipo de sobremesa o sin sensor
    return {"pct": round(b.percent), "plugged": bool(b.power_plugged)}


class ProbeLoop:
    def __init__(self, bt_patterns: list[str], interval: float = 8.0):
        self.patterns = [p.lower() for p in bt_patterns]
        self.interval = interval
        self.audio_devices: list[str] = []
        self.bt_matches: dict[str, str] = {}   # alias -> nombre real, p.ej. "jbl" -> "Auriculares (JBL Tune 510BT)"
        self.battery = None
        self.override: dict[str, str] | None = None   # para pruebas: forzar dispositivos
        self._stop = threading.Event()

    def poll_once(self):
        devs = connected_audio_devices()
        self.audio_devices = devs
        matches = {}
        for p in self.patterns:
            for d in devs:
                if p in d.lower():
                    matches[p] = d
                    break
        self.bt_matches = self.override if self.override is not None else matches
        self.battery = battery()

    def start(self):
        def loop():
            while not self._stop.is_set():
                try:
                    self.poll_once()
                except Exception:
                    pass
                self._stop.wait(self.interval)
        threading.Thread(target=loop, name="probes", daemon=True).start()

    def stop(self): self._stop.set()
