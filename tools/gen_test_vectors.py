"""Genera protocol/test-vectors/v1.json: vectores deterministas para validar otras
implementaciones (Kotlin/Android) contra la de referencia."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent-py"))
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from nexo_agent.crypto import hkdf, load_priv, pub_bytes, node_id_from_pub, scrypt_key
from nexo_agent.util import b64e, canonical
from nexo_agent.pairing import normalize

mesh_key = bytes(range(32)); seed = bytes([7] * 32); nonce = bytes([9] * 12)
priv = load_priv(seed); pub = pub_bytes(priv); nid = node_id_from_pub(pub)
hdr = {"v": 1, "mesh": "0011223344ff", "from": nid, "ts": 1764642824123}
inner = {"type": "cmd", "id": "00000000000000aa", "action": "ping", "args": {}, "to": None, "hops": 0, "path": [nid]}
tkey = hkdf(mesh_key, "nexomesh/transport/v1")
ct = AESGCM(tkey).encrypt(nonce, canonical(inner), canonical(hdr))
env = {**hdr, "nonce": b64e(nonce), "ct": b64e(ct)}
env["sig"] = b64e(priv.sign(canonical(env)))
out = {
  "ed25519_seed_hex": seed.hex(), "ed25519_pub_b64": b64e(pub), "node_id": nid,
  "mesh_key_hex": mesh_key.hex(),
  "transport_key_hex": tkey.hex(), "media_key_hex": hkdf(mesh_key, "nexomesh/media-token/v1").hex(),
  "aad_canonical": canonical(hdr).decode(), "inner_canonical": canonical(inner).decode(),
  "envelope": env,
  "pairing": {"code_input": "5k8zc-tjpqn", "normalized": normalize("5k8zc-tjpqn"), "pid": "3bc55fb9",
              "pair_key_hex": scrypt_key(normalize("5k8zc-tjpqn"), b"nexopair:3bc55fb9").hex()},
  "vault_sync_key_hex_for_master_'llave-maestra-123'": scrypt_key("llave-maestra-123", b"nexomesh/vault-sync/v1").hex(),
}
p = Path(__file__).resolve().parents[1] / "protocol/test-vectors/v1.json"
p.write_text(json.dumps(out, indent=2, ensure_ascii=False)); print("escrito", p)
