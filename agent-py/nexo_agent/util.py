import base64, json, time, hashlib, ipaddress, socket
import psutil

def now_ms() -> int:
    return int(time.time() * 1000)

def b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()

def b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))

def canonical(obj) -> bytes:
    """JSON canónico: claves ordenadas, sin espacios, UTF-8. Lo usan firmas y AAD."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()

def sha256_hex(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()

TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")

def local_ipv4() -> list[dict]:
    """Interfaces IPv4 activas (excepto loopback) con su broadcast dirigido."""
    out = []
    stats = psutil.net_if_stats()
    for ifname, addrs in psutil.net_if_addrs().items():
        st = stats.get(ifname)
        if st and not st.isup:
            continue
        for a in addrs:
            if a.family != socket.AF_INET or a.address.startswith("127.") or a.address.startswith("169.254."):
                continue
            try:
                net = ipaddress.ip_network(f"{a.address}/{a.netmask}", strict=False)
                bcast = str(net.broadcast_address) if net.prefixlen < 31 else None
            except ValueError:
                bcast = None
            ip = ipaddress.ip_address(a.address)
            out.append({"if": ifname, "ip": a.address, "broadcast": bcast,
                        "tailscale": ip in TAILSCALE_NET})
    return out
