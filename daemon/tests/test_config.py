import os

os.environ.setdefault("XDG_CONFIG_HOME", "/tmp/atomecho-test-config")

from atomecho.config import Config


def test_defaults():
    c = Config()
    assert c.network.device_port == 17845
    assert c.network.api_port == 17846
    assert c.chimes.enabled is True


def test_merge_types():
    c = Config()
    c.merge({"chimes": {"volume": "0.5", "enabled": False},
             "network": {"device_port": 20000},
             "bogus_section": {"x": 1},
             "audio": {"bogus_key": True}})
    assert c.chimes.volume == 0.5
    assert c.chimes.enabled is False
    assert c.network.device_port == 20000
    assert not hasattr(c.audio, "bogus_key")


def test_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    c = Config()
    c.chimes.volume = 0.33
    c.save()
    c2 = Config.load()
    assert abs(c2.chimes.volume - 0.33) < 1e-6
