"""Configuración del agente (config.json en el directorio de datos)."""
import json, os, platform, socket, sys
from dataclasses import dataclass, field, asdict
from pathlib import Path

def default_data_dir() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home())) / "NexoMesh"
    return Path.home() / ".config" / "nexomesh"

@dataclass
class MediaShare:
    name: str                 # alias público, p.ej. "musica"
    path: str                 # carpeta local autorizada
    max_kbps: int = 4000      # límite de tasa de bits por stream (kilobits/s)
    allow: list[str] = field(default_factory=lambda: ["*"])  # node_ids autorizados o "*"

@dataclass
class TVConfig:
    alias: str                # "sala"
    kind: str                 # "androidtv" (ADB) | "samsung" (WebSocket Tizen)
    host: str
    port: int = 0             # 0 = puerto por defecto del tipo

@dataclass
class Config:
    node_name: str = field(default_factory=lambda: socket.gethostname())
    udp_port: int = 47800                   # descubrimiento / latidos
    http_port: int = 47801                  # API de malla + UI + streaming
    bind: str = "0.0.0.0"
    heartbeat_s: float = 5.0
    peer_timeout_s: float = 16.0            # >3 latidos perdidos = nodo caído
    static_peers: list[str] = field(default_factory=list)   # IPs Tailscale/remotas p.ej. "100.101.2.3"
    mdns: bool = True
    ui_allow_remote: bool = False           # la UI/API local solo desde 127.0.0.1
    bt_audio_patterns: list[str] = field(default_factory=lambda: ["JBL"])  # nombres de audífonos a detectar
    vault_autolock_min: int = 10
    clipboard_clear_s: int = 30
    media_shares: list[MediaShare] = field(default_factory=list)
    tvs: list[TVConfig] = field(default_factory=list)
    player_cmd: list[str] = field(default_factory=list)     # p.ej. ["mpv", "--no-video"]; vacío = autodetectar
    data_dir: str = ""

    @property
    def dir(self) -> Path:
        return Path(self.data_dir) if self.data_dir else default_data_dir()

    @property
    def platform(self) -> str:
        return {"win32": "windows", "darwin": "macos"}.get(sys.platform, platform.system().lower())

    @classmethod
    def load(cls, data_dir: Path | None = None) -> "Config":
        d = data_dir or default_data_dir()
        f = d / "config.json"
        if f.exists():
            raw = json.loads(f.read_text(encoding="utf-8"))
            raw["media_shares"] = [MediaShare(**s) for s in raw.get("media_shares", [])]
            raw["tvs"] = [TVConfig(**t) for t in raw.get("tvs", [])]
            raw["data_dir"] = str(d)
            known = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__}
            return cls(**known)
        c = cls(data_dir=str(d))
        c.save()
        return c

    def save(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        d = asdict(self); d.pop("data_dir")
        (self.dir / "config.json").write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
