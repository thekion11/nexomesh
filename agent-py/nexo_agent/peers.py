"""Tabla de pares + motor de enrutamiento por capacidades.

Cada latido actualiza la foto de un par. Una orden dirigida a una capacidad
(p.ej. "audio.bt:jbl") se resuelve al nodo vivo que la anuncia en ese instante.
"""
import threading, time
from dataclasses import dataclass, field

@dataclass
class Peer:
    node_id: str
    name: str = "?"
    platform: str = "?"
    port: int = 47801
    addrs: list[str] = field(default_factory=list)
    src_addr: str = ""                 # IP de origen del último latido (la más fiable)
    caps: list[str] = field(default_factory=list)
    details: dict = field(default_factory=dict)
    battery: dict | None = None
    vault: dict = field(default_factory=dict)
    members_hash: str = ""
    seq: int = 0
    last_seen: float = 0.0
    rtt_ms: float | None = None
    via: str = "lan"                   # lan | tailscale | static

    def alive(self, timeout: float) -> bool:
        return time.time() - self.last_seen < timeout

    def candidate_addrs(self) -> list[str]:
        out = [self.src_addr] if self.src_addr else []
        out += [a for a in self.addrs if a not in out]
        return out

    def public(self, timeout: float) -> dict:
        return {"node_id": self.node_id, "name": self.name, "platform": self.platform,
                "addr": self.src_addr, "addrs": self.addrs, "port": self.port, "caps": self.caps,
                "details": self.details, "battery": self.battery, "vault": self.vault,
                "age_s": round(time.time() - self.last_seen, 1), "alive": self.alive(timeout),
                "rtt_ms": self.rtt_ms, "via": self.via}


def cap_matches(have: str, want: str) -> bool:
    """'audio.bt' casa con 'audio.bt:jbl'; 'audio.bt:jbl' casa solo consigo mismo (o subalias)."""
    return have == want or have.startswith(want + ":") or have.startswith(want + ".")


class PeerTable:
    def __init__(self, timeout: float):
        self.timeout = timeout
        self._peers: dict[str, Peer] = {}
        self._lock = threading.Lock()

    def update(self, node_id: str, body: dict, src: str, seq: int) -> tuple[Peer, bool]:
        with self._lock:
            p = self._peers.get(node_id)
            is_new = p is None or not p.alive(self.timeout)
            if p is None:
                p = self._peers[node_id] = Peer(node_id)
            p.seq = seq
            p.name = body.get("name", p.name)
            p.platform = body.get("platform", p.platform)
            p.port = int(body.get("port", p.port))
            p.addrs = list(body.get("addrs", []))[:8]
            p.src_addr = src
            p.caps = list(body.get("caps", []))[:64]
            p.details = body.get("details", {})
            p.battery = body.get("battery")
            p.vault = body.get("vault", {})
            p.members_hash = body.get("members_hash", "")
            p.via = "tailscale" if src.startswith("100.") else "lan"
            p.last_seen = time.time()
            return p, is_new

    def get(self, node_id: str) -> Peer | None:
        return self._peers.get(node_id)

    def alive(self) -> list[Peer]:
        return [p for p in self._peers.values() if p.alive(self.timeout)]

    def all(self) -> list[Peer]:
        return list(self._peers.values())

    def forget(self, node_id: str):
        with self._lock:
            self._peers.pop(node_id, None)

    # ---------- Enrutamiento ----------
    @staticmethod
    def score(caps: list[str], battery: dict | None, want: str, is_local: bool, age_s: float,
              rtt_ms: float | None) -> float:
        """Mayor es mejor. -inf = no apto."""
        if not any(cap_matches(c, want) for c in caps):
            return float("-inf")
        s = 100.0
        if is_local:
            s += 30                       # evita un salto de red
        if battery:
            s += 15 if battery.get("plugged") else battery.get("pct", 50) / 10
            if not battery.get("plugged") and battery.get("pct", 100) < 15:
                s -= 40                   # nodo a punto de morir: último recurso
        else:
            s += 15                       # sin batería = enchufado (sobremesa)
        s -= min(age_s, 15)               # latido más fresco gana
        if rtt_ms:
            s -= min(rtt_ms / 20, 10)
        return s

    def resolve(self, want_cap: str, local_caps: list[str], local_battery: dict | None,
                local_id: str) -> list[str]:
        """Lista ordenada de node_ids candidatos (el primero es el mejor)."""
        cands = []
        ls = self.score(local_caps, local_battery, want_cap, True, 0, None)
        if ls > float("-inf"):
            cands.append((ls, local_id))
        for p in self.alive():
            s = self.score(p.caps, p.battery, want_cap, False, time.time() - p.last_seen, p.rtt_ms)
            if s > float("-inf"):
                cands.append((s, p.node_id))
        cands.sort(key=lambda t: -t[0])
        return [nid for _, nid in cands]
