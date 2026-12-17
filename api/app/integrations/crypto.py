"""Credential encryption: AES-256-GCM with a random 96-bit nonce per message.

Envelope: `v1.<base64url(nonce || ciphertext || tag)>`. The version prefix selects the key/algorithm, so a later `v2`
(new key, key id, ...) can coexist with v1 rows and `needs_rotation()` tells a re-encrypt job what to rewrite. The
associated data binds a ciphertext to its purpose, so a stored secret cannot be swapped into another column.

Plaintext and keys are never logged and never put in exception messages.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config import Settings

VERSION = "v1"
_NONCE_BYTES = 12
_AAD = b"foundry-integrations"


class CryptoError(Exception):
    """Encryption is unavailable or a ciphertext is invalid / tampered. The message never contains key material."""


def generate_key() -> str:
    """A fresh INTEGRATIONS_ENCRYPTION_KEY value."""
    return base64.urlsafe_b64encode(os.urandom(32)).decode()


class Crypto:
    def __init__(self, key: str) -> None:
        try:
            raw = base64.urlsafe_b64decode(key.strip() + "=" * (-len(key.strip()) % 4))
        except (binascii.Error, ValueError):
            raise CryptoError("INTEGRATIONS_ENCRYPTION_KEY is not valid urlsafe base64") from None
        if len(raw) != 32:
            raise CryptoError("INTEGRATIONS_ENCRYPTION_KEY must decode to exactly 32 bytes")
        self._aead = AESGCM(raw)

    @classmethod
    def from_settings(cls, settings: Settings) -> Crypto | None:
        """None when the key is unset or invalid (the feature is then "not configured")."""
        key = settings.INTEGRATIONS_ENCRYPTION_KEY
        if key is None or not key.get_secret_value().strip():
            return None
        try:
            return cls(key.get_secret_value())
        except CryptoError:
            return None

    def encrypt(self, plaintext: str, aad: str = "") -> str:
        nonce = os.urandom(_NONCE_BYTES)
        blob = nonce + self._aead.encrypt(nonce, plaintext.encode(), _AAD + aad.encode())
        return f"{VERSION}.{base64.urlsafe_b64encode(blob).decode()}"

    def decrypt(self, token: str, aad: str = "") -> str:
        version, _, body = token.partition(".")
        if version != VERSION or not body:
            raise CryptoError("unsupported or malformed ciphertext")
        try:
            blob = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
            if len(blob) < _NONCE_BYTES + 16:
                raise CryptoError("unsupported or malformed ciphertext")
            return self._aead.decrypt(blob[:_NONCE_BYTES], blob[_NONCE_BYTES:], _AAD + aad.encode()).decode()
        except (binascii.Error, ValueError, InvalidTag):
            raise CryptoError("ciphertext is corrupt or was encrypted with another key") from None

    def encrypt_json(self, value: Any, aad: str = "") -> str:
        return self.encrypt(json.dumps(value, separators=(",", ":")), aad)

    def decrypt_json(self, token: str, aad: str = "") -> Any:
        try:
            return json.loads(self.decrypt(token, aad))
        except json.JSONDecodeError:
            raise CryptoError("decrypted payload is not JSON") from None


def needs_rotation(token: str) -> bool:
    """True for any envelope that is not the current version."""
    return not token.startswith(f"{VERSION}.")
