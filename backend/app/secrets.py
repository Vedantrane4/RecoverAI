"""Resolve tenant TMS keys from named secrets. Keys are never stored in the database."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Mapping

KEY_REF_RE = re.compile(r"^TMS_KEY_[A-Z0-9_]{1,40}$")
REPO_ENV = Path(__file__).resolve().parents[2] / ".env"


class MissingSecret(LookupError):
    pass


class KeyResolver:
    """Looks up ``TMS_KEY_*`` names in a mapping (process env, then the git-ignored .env)."""

    def __init__(self, values: Mapping[str, str]) -> None:
        self._values = dict(values)

    @classmethod
    def from_environment(cls, env_file: Path | None = REPO_ENV) -> "KeyResolver":
        values: dict[str, str] = {}
        if env_file is not None and env_file.exists():
            for line in env_file.read_text(encoding="utf8").splitlines():
                name, sep, value = line.partition("=")
                if sep and KEY_REF_RE.match(name.strip()):
                    values[name.strip()] = value.strip()
        values.update({k: v for k, v in os.environ.items() if KEY_REF_RE.match(k)})
        return cls(values)

    def resolve(self, key_ref: str) -> str:
        if not KEY_REF_RE.match(key_ref):
            raise MissingSecret("invalid key reference")
        value = self._values.get(key_ref)
        if not value:
            raise MissingSecret(f"secret {key_ref} not configured")
        return value
