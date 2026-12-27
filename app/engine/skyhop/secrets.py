"""API keys, kept in one file in Skyhop's data folder so they travel with the USB drive.

Without a passphrase the file is readable by anyone who has the drive; the setup screen says so.
With one, the keys are encrypted with AES-256-GCM under a key derived by scrypt, and the file is
useless without the passphrase. The passphrase itself is never written anywhere.

    {"version": 1, "keys": {"openai": "..."}}                              plain
    {"version": 1, "salt": "...", "nonce": "...", "sealed": "..."}         with a passphrase
"""

from __future__ import annotations

import base64
import json
import os
import secrets as random
import threading
from pathlib import Path

MIN_PASSPHRASE = 8
SCRYPT = {"n": 2**17, "r": 8, "p": 1}  # about 128 MB and a fraction of a second per guess
_AAD = b"skyhop-keys-v1"

_lock = threading.RLock()
_open: tuple[bytes, bytes] | None = None  # (salt, derived key) while an encrypted file is unlocked


class Locked(Exception):
    """The keys are encrypted and the passphrase has not been given yet."""


def _file() -> Path:
    from skyhop.config import config_dir

    return config_dir() / "keys.json"


def _read() -> dict:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"version": 1, "keys": {}}
    except (OSError, json.JSONDecodeError) as e:
        raise RuntimeError(f"Could not read the saved keys: {type(e).__name__}") from None
    return data if isinstance(data, dict) else {"version": 1, "keys": {}}


def _write(data: dict) -> None:
    """Replace the file in one step, so pulling out the drive never leaves half of one."""
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = path.with_suffix(".new")
    fd = os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(fresh, path)


def _derive(passphrase: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    return Scrypt(salt=salt, length=32, **SCRYPT).derive(passphrase.encode("utf-8"))


def _seal(keys: dict, salt: bytes, derived: bytes) -> dict:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = random.token_bytes(12)
    sealed = AESGCM(derived).encrypt(nonce, json.dumps(keys).encode("utf-8"), _AAD)
    return {"version": 1, **{k: base64.b64encode(v).decode("ascii")
                             for k, v in (("salt", salt), ("nonce", nonce), ("sealed", sealed))}}


def _unseal(data: dict, derived: bytes) -> dict:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    try:
        plain = AESGCM(derived).decrypt(base64.b64decode(data["nonce"]), base64.b64decode(data["sealed"]), _AAD)
    except InvalidTag:
        raise ValueError("That passphrase is not right") from None
    return json.loads(plain)


def _keys() -> dict:
    data = _read()
    if "sealed" not in data:
        return dict(data.get("keys") or {})
    if _open is None:
        raise Locked("Enter your passphrase to unlock the saved keys")
    return _unseal(data, _open[1])


def _save(keys: dict) -> None:
    _write(_seal(keys, *_open) if _open is not None else {"version": 1, "keys": keys})


def protected() -> bool:
    """True when a passphrase is set."""
    with _lock:
        return "sealed" in _read()


def locked() -> bool:
    with _lock:
        return "sealed" in _read() and _open is None


def unlock(passphrase: str) -> None:
    global _open
    with _lock:
        data = _read()
        if "sealed" not in data:
            return
        salt = base64.b64decode(data["salt"])
        derived = _derive(passphrase, salt)
        _unseal(data, derived)  # raises when it is the wrong one
        _open = (salt, derived)


def lock() -> None:
    global _open
    with _lock:
        _open = None


def set_passphrase(passphrase: str) -> None:
    """Encrypt the keys under a new passphrase, or store them plainly again when it is empty."""
    global _open
    with _lock:
        keys = _keys()  # refuses while locked
        if passphrase:
            if len(passphrase) < MIN_PASSPHRASE:
                raise ValueError(f"Use at least {MIN_PASSPHRASE} characters")
            salt = random.token_bytes(16)
            _open = (salt, _derive(passphrase, salt))
        else:
            _open = None
        _save(keys)


def get_key(provider: str) -> str | None:
    with _lock:
        try:
            return _keys().get(provider) or None
        except (Locked, RuntimeError):
            return None


def set_key(provider: str, key: str) -> bool:
    with _lock:
        keys = _keys()  # Locked reaches the user: saving now would lose the other keys
        if key:
            keys[provider] = key
        else:
            keys.pop(provider, None)
        try:
            _save(keys)
        except OSError:
            return False
        return True
