"""Pruebas que solo corren en Windows (CI windows-latest o tu laptop): las APIs del sistema reales."""
import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="solo Windows")


def test_dpapi_roundtrip():
    from nexo_agent.keystore import protect, unprotect
    blob = protect(b"secreto")
    assert blob.startswith(b"DPAPI") and blob != b"DPAPIsecreto"
    assert unprotect(blob) == b"secreto"


def test_keystore_file_is_protected(tmp_path):
    from nexo_agent.keystore import KeyStore
    ks = KeyStore(tmp_path / "node.key", "ci"); ks.create_mesh()
    raw = (tmp_path / "node.key").read_bytes()
    assert raw.startswith(b"DPAPI") and b"priv" not in raw
    assert KeyStore(tmp_path / "node.key", "ci").node_id == ks.node_id


def test_clipboard_unicode_roundtrip():
    from nexo_agent import system_control as s
    try:
        prev = s._win_clipboard()
    except RuntimeError:
        pytest.skip("sin portapapeles en esta sesión")
    s._clip_write("NexoMesh ñandú €42 ✓")
    assert s._win_clipboard() == "NexoMesh ñandú €42 ✓"
    s._clip_write(prev or "")


def test_probes_do_not_crash():
    from nexo_agent.probes import connected_audio_devices, battery
    assert isinstance(connected_audio_devices(), list)
    battery()


def test_misc_system_calls_do_not_crash():
    from nexo_agent import system_control as s
    s.find_player(); s.current_wifi()
    from nexo_agent.modules.tv import adb_path
    adb_path(None)
