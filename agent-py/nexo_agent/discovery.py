"""Descubrimiento sin router: UDP broadcast (todas las interfaces) + mDNS opcional +
unicast a pares estáticos (Tailscale). No requiere IP fija ni tocar el router.

Paquetes UDP:
  * Sobre firmado/cifrado de la malla (latido)       -> {"v":1,"mesh":...,"sig":...}
  * Baliza de emparejamiento (texto plano, temporal) -> {"nexopair":1,"pid":...}
"""
import asyncio, json, logging, socket, time
from .util import local_ipv4

log = logging.getLogger("nexo.discovery")
MAX_DGRAM = 8192

class _Proto(asyncio.DatagramProtocol):
    def __init__(self, on_packet):
        self.on_packet = on_packet
    def datagram_received(self, data, addr):
        if len(data) > MAX_DGRAM:
            return
        try:
            msg = json.loads(data)
        except (ValueError, UnicodeDecodeError):
            return
        if isinstance(msg, dict):
            self.on_packet(msg, addr[0])
    def error_received(self, exc):
        log.debug("udp error: %s", exc)


class Discovery:
    def __init__(self, port: int, static_peers: list[str], on_packet):
        self.port = port
        self.static_peers = list(static_peers)
        self.extra_targets: set[str] = set()      # descubiertos vía mDNS
        self.peer_unicast: set[str] = set()       # pares remotos conocidos (Tailscale) para mantener el enlace
        self.on_packet = on_packet
        self.transport = None
        self._zc = None
        self.own_ips: set[str] = set()

    async def start(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(("0.0.0.0", self.port))
        sock.setblocking(False)
        loop = asyncio.get_running_loop()
        self.transport, _ = await loop.create_datagram_endpoint(lambda: _Proto(self._recv), sock=sock)
        log.info("UDP descubrimiento escuchando en :%d", self.port)

    def _recv(self, msg: dict, src: str):
        self.on_packet(msg, src)

    def targets(self) -> set[str]:
        ifs = local_ipv4()
        self.own_ips = {i["ip"] for i in ifs}
        t = {"255.255.255.255"}
        t |= {i["broadcast"] for i in ifs if i["broadcast"] and not i["tailscale"]}
        t |= set(self.static_peers) | self.extra_targets | self.peer_unicast
        return t - self.own_ips

    def send(self, msg: dict):
        if not self.transport:
            return
        data = json.dumps(msg, separators=(",", ":")).encode()
        for ip in self.targets():
            try:
                self.transport.sendto(data, (ip, self.port))
            except OSError as e:     # p.ej. red inalcanzable al cambiar de Wi-Fi a hotspot
                log.debug("sendto %s falló: %s", ip, e)

    # ---------- mDNS (zeroconf) ----------
    def start_mdns(self, node_id: str, mesh_tag: str, http_port: int):
        try:
            from zeroconf import Zeroconf, ServiceInfo, ServiceBrowser
        except ImportError:
            log.info("zeroconf no instalado: mDNS desactivado")
            return
        svc = "_nexomesh._udp.local."
        ips = [socket.inet_aton(i["ip"]) for i in local_ipv4() if not i["tailscale"]]
        try:
            self._zc = Zeroconf()
            info = ServiceInfo(svc, f"nx-{node_id}.{svc}", addresses=ips, port=self.port,
                               properties={"m": mesh_tag, "h": str(http_port)})
            self._zc.register_service(info)
        except Exception as e:
            log.warning("mDNS no disponible (%s): se sigue con broadcast/unicast", type(e).__name__)
            return
        outer = self

        class L:
            def add_service(self, zc, type_, name):
                i = zc.get_service_info(type_, name, 2000)
                if i and i.properties.get(b"m", b"").decode() == mesh_tag:
                    for a in i.parsed_addresses():
                        outer.extra_targets.add(a)
            def update_service(self, zc, type_, name): self.add_service(zc, type_, name)
            def remove_service(self, zc, type_, name): pass
        ServiceBrowser(self._zc, svc, L())
        log.info("mDNS anunciado como nx-%s", node_id)

    def close(self):
        if self.transport:
            self.transport.close()
        if self._zc:
            try:
                self._zc.unregister_all_services(); self._zc.close()
            except Exception:
                pass
