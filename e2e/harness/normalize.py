"""Normalise volatile values so responses from two runs / two backends are comparable.

Kept: seed UUIDs (fixed), seed timestamps (2025-01-01T00:00:00*), ordering, every field name and status.
Replaced: other timestamps, UUIDs (numbered by first appearance within a scenario), JWTs, API keys.
Request bodies are never recorded (they may carry credentials); only method + normalised path are.
"""
from __future__ import annotations

import re
from typing import Any

UUID_RE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
SEED_UUID_RE = re.compile(r"^00000000-0000-4000-8000-0000000000[0-9a-f]{2}$", re.I)
ISO_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})")
JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*")
DISPLAY_PREFIX_RE = re.compile(r"\bfnd_[A-Za-z0-9_-]{4}\.\.\.[A-Za-z0-9_-]{4}")  # generated key display prefix
KEY_RE = re.compile(r"\bfnd_[A-Za-z0-9_-]{6,}")
TOKEN_RE = re.compile(r"(?<=token=)[A-Za-z0-9_-]{43}")  # one-time credential links (random every run)
ACCESS_TOKEN_RE = re.compile(r"\b[a-f0-9]{64}\b")  # access-preview confirmation tokens: hashes over per-run uuids
KEY_PREFIX_RE = re.compile(r"\bfnd_[0-9a-f]{4}\b")  # display prefix of the per-run seeded key (random each run)

KEPT_HEADERS = {"content-type", "cache-control", "location", "www-authenticate", "allow",
                "access-control-allow-origin", "access-control-allow-methods", "access-control-allow-headers"}


class Normalizer:
    def __init__(self) -> None:
        self._uuids: dict[str, str] = {}

    def _uuid(self, m: re.Match[str]) -> str:
        u = m.group(0).lower()
        if SEED_UUID_RE.match(u):
            return u
        return self._uuids.setdefault(u, f"<uuid:{len(self._uuids) + 1}>")

    def string(self, s: str) -> str:
        s = JWT_RE.sub("<jwt>", s)
        s = DISPLAY_PREFIX_RE.sub("<apikey-display-prefix>", s)
        s = KEY_RE.sub("<apikey>", s)
        s = TOKEN_RE.sub("<link-token>", s)
        s = ACCESS_TOKEN_RE.sub("<access-token>", s)
        s = KEY_PREFIX_RE.sub("<apikey-prefix>", s)
        s = ISO_RE.sub(lambda m: m.group(0) if m.group(0).startswith("2025-01-01T00:00:00") else "<ts>", s)
        return UUID_RE.sub(self._uuid, s)

    def value(self, v: Any) -> Any:
        if isinstance(v, str):
            return self.string(v)
        if isinstance(v, list):
            return [self.value(x) for x in v]
        if isinstance(v, dict):
            return {self.string(k): self.value(x) for k, x in v.items()}  # keys too: trackers are keyed by uuid
        return v

    def cookie(self, raw: str) -> str:
        """name=<value> + attributes; keeps Max-Age/Path/HttpOnly/Secure/SameSite, drops Expires (absolute time)."""
        name_value, *attrs = [p.strip() for p in raw.split(";")]
        name, _, val = name_value.partition("=")
        kept = [a for a in attrs if not a.lower().startswith("expires=")]
        return "; ".join([f"{name}={'<set>' if val else ''}", *kept])

    def headers(self, resp_headers) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k in sorted({h.lower() for h in resp_headers.keys()}):
            if k == "set-cookie":
                out[k] = sorted(self.cookie(c) for c in resp_headers.get_list("set-cookie"))
            elif k in KEPT_HEADERS:
                out[k] = self.string(resp_headers[k]).lower() if k == "content-type" else self.string(resp_headers[k])
        return out
