import json

import pytest

from skyhop import secrets
from skyhop.config import config_dir

REAL = {name: getattr(secrets, name) for name in ("get_key", "set_key")}  # conftest swaps these for a dict

@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch, no_keychain):
    monkeypatch.setenv("SKYHOP_HOME", str(tmp_path))
    for name, function in REAL.items():
        monkeypatch.setattr(secrets, name, function)
    monkeypatch.setattr(secrets, "SCRYPT", {"n": 2**10, "r": 8, "p": 1})
    secrets.lock()
    yield
    secrets.lock()


def saved() -> str:
    return (config_dir() / "keys.json").read_text(encoding="utf-8")


def test_a_key_is_saved_and_removed():
    assert secrets.set_key("openai", "dummy-1")
    assert secrets.get_key("openai") == "dummy-1"
    secrets.set_key("openai", "")
    assert secrets.get_key("openai") is None


def test_a_passphrase_hides_the_keys_and_opens_them_again():
    secrets.set_key("openai", "dummy-1")
    secrets.set_passphrase("correct horse")
    assert "dummy-1" not in saved() and "correct horse" not in saved()
    secrets.lock()
    assert secrets.locked() and secrets.get_key("openai") is None
    with pytest.raises(ValueError):
        secrets.unlock("wrong horse")
    assert secrets.locked()
    secrets.unlock("correct horse")
    assert secrets.get_key("openai") == "dummy-1"


def test_saving_while_locked_is_refused_and_loses_nothing():
    secrets.set_key("openai", "dummy-1")
    secrets.set_passphrase("correct horse")
    before = saved()
    secrets.lock()
    with pytest.raises(secrets.Locked):
        secrets.set_key("gemini", "dummy-2")
    with pytest.raises(secrets.Locked):
        secrets.set_passphrase("")
    assert saved() == before


def test_a_new_key_under_a_passphrase_is_encrypted_with_a_new_nonce():
    secrets.set_passphrase("correct horse")
    first = json.loads(saved())["nonce"]
    secrets.set_key("openai", "dummy-1")
    assert json.loads(saved())["nonce"] != first and "dummy-1" not in saved()


def test_the_passphrase_can_be_turned_off_and_must_not_be_short():
    secrets.set_key("openai", "dummy-1")
    with pytest.raises(ValueError):
        secrets.set_passphrase("short")
    secrets.set_passphrase("correct horse")
    secrets.set_passphrase("")
    assert not secrets.protected() and secrets.get_key("openai") == "dummy-1"
