"""Verifica con la implementación Python un sobre sellado por Kotlin (VectorsTest.writeInteropEnvelope).
Uso: python tools/check_interop.py android/core-protocol/build/interop/kotlin_envelope.json"""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent-py"))
from nexo_agent.crypto import open_envelope, load_priv, pub_bytes

vec = json.loads((Path(__file__).resolve().parents[1] / "protocol/test-vectors/v1.json").read_text(encoding="utf-8"))
pub = pub_bytes(load_priv(bytes.fromhex(vec["ed25519_seed_hex"])))
env = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
inner = open_envelope(env, "0011223344ff", bytes.fromhex(vec["mesh_key_hex"]),
                      lambda n: pub if n == vec["node_id"] else None)
assert inner["action"] == "ping" and inner["txt"] == "ñandú €", inner
print("OK: Python abre y verifica el sobre firmado por Kotlin:", inner)
