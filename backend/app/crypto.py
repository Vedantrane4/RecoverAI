"""Encryption for evaluator-supplied TMS keys at rest (Fernet, key derived from SESSION_SECRET).

Live mode requires SESSION_SECRET (>= 32 chars). Fake mode without one uses a fixed, clearly
non-secret development key so local restarts keep working; never use fake mode with real keys
you care about.
"""
from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

FAKE_MODE_DEV_SECRET = "recoverai-fake-mode-development-only-secret"


class CredentialError(LookupError):
    pass


class KeyBox:
    def __init__(self, secret: str) -> None:
        derived = hashlib.sha256(b"recoverai/tenant-key/v1:" + secret.encode()).digest()
        self._fernet = Fernet(base64.urlsafe_b64encode(derived))

    def seal(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode()).decode()

    def open(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except InvalidToken:
            raise CredentialError("stored credential cannot be decrypted") from None
