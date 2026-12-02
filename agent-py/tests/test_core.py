"""Pruebas unitarias multiplataforma: criptografía, vectores del protocolo, bóveda, enrutamiento."""
import json, subprocess, sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent-py"))
from nexo_agent.crypto import seal, open_envelope, CryptoError, new_identity, pub_bytes, node_id_from_pub
from nexo_agent.peers import PeerTable, cap_matches
from nexo_agent.vault import Vault, VaultLocked


def test_test_vectors_are_current(tmp_path):
    """Los vectores publicados deben coincidir con la implementación (contrato con Android)."""
    vec = ROOT / "protocol/test-vectors/v1.json"
    before = vec.read_text(encoding="utf-8")
    subprocess.run([sys.executable, str(ROOT / "tools/gen_test_vectors.py")], check=True, capture_output=True)
    after = vec.read_text(encoding="utf-8")
    vec.write_text(before, encoding="utf-8")
    assert json.loads(before) == json.loads(after)


def test_envelope_roundtrip_and_tamper():
    k = new_identity(); nid = node_id_from_pub(pub_bytes(k)); key = b"\x01" * 32
    env = seal("aabbccddeeff", key, nid, k, {"type": "ping"})
    lookup = lambda n: pub_bytes(k) if n == nid else None
    assert open_envelope(env, "aabbccddeeff", key, lookup) == {"type": "ping"}
    for field, val in (("ct", env["ct"][:-2] + "AA"), ("from", "0" * 16), ("mesh", "000000000000")):
        with pytest.raises(CryptoError):
            open_envelope({**env, field: val}, "aabbccddeeff", key, lookup)
    with pytest.raises(CryptoError):
        open_envelope(env, "aabbccddeeff", b"\x02" * 32, lookup)


def test_cap_matching_and_routing():
    assert cap_matches("audio.bt:jbl", "audio.bt") and not cap_matches("audio.btx", "audio.bt")
    t = PeerTable(16)
    t.update("a" * 16, {"caps": ["audio.bt:jbl"], "battery": {"pct": 90, "plugged": True}}, "10.0.0.2", 1)
    t.update("b" * 16, {"caps": ["audio.bt:jbl"], "battery": {"pct": 8, "plugged": False}}, "10.0.0.3", 1)
    assert t.resolve("audio.bt:jbl", [], None, "self")[0] == "a" * 16   # la de batería baja va última
    assert t.resolve("tv:sala", [], None, "self") == []


def test_vault_lww_and_master_isolation(tmp_path):
    a = Vault(tmp_path / "a.json", "a" * 16); a.create("llave-maestra-123")
    b = Vault(tmp_path / "b.json", "b" * 16); b.create("llave-maestra-123")
    c = Vault(tmp_path / "c.json", "c" * 16); c.create("otra-llave-distinta")
    e = a.upsert({"type": "password", "title": "Gmail", "secret": "ñandú€"})
    give, _ = a.diff_against(b.manifest())
    assert b.merge(b.open_entries(a.seal_entries(give))) == 1 and b.get(e["id"])["secret"] == "ñandú€"
    with pytest.raises(ValueError):
        c.open_entries(a.seal_entries(give))
    a.lock()
    with pytest.raises(VaultLocked):
        a.list()
    with pytest.raises(ValueError):
        a.unlock("incorrecta-xxx")
