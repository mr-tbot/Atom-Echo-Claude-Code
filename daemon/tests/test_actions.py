import os

os.environ.setdefault("XDG_CONFIG_HOME", "/tmp/atomecho-test-config")

from atomecho.config import Config


def test_actions_defaults():
    c = Config()
    assert c.actions.mode == "auto"
    assert c.actions.press == "ctrl+d"
    assert c.actions.longpress == "Return"
    assert c.actions.press_toggles_mic is True


def test_actions_merge():
    c = Config()
    c.merge({"actions": {"mode": "keystroke", "press": "ctrl+shift+v",
                         "doublepress": "F13", "press_toggles_mic": "false"}})
    assert c.actions.mode == "keystroke"
    assert c.actions.press == "ctrl+shift+v"
    assert c.actions.doublepress == "F13"
    assert c.actions.press_toggles_mic is False


def test_api_token_autogen_when_exposed(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    c = Config()
    c.network.api_bind = "0.0.0.0"
    c.save()
    loaded = Config.load()
    assert loaded.network.api_bind == "0.0.0.0"
    assert len(loaded.network.api_token) >= 32  # never exposed without a token


def test_loopback_keeps_empty_token(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    c = Config()
    c.save()
    assert Config.load().network.api_token == ""
