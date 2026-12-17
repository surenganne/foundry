"""Request helpers that reproduce JavaScript semantics the legacy contract depends on."""

import json
import math
import re
from typing import Any
from urllib.parse import urlsplit

from fastapi import Request

from app.core.errors import ApiError
from app.core.response import ErrorCode

# String.prototype.trim() whitespace set (differs from Python's str.strip()).
_JS_WS = (
    "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000\ufeff"
)
UUID_RE = re.compile(
    r"^(?:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-8][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}"
    r"|00000000-0000-0000-0000-000000000000|ffffffff-ffff-ffff-ffff-ffffffffffff)$"
)  # zod 4 z.string().uuid()


def js_trim(s: str) -> str:
    return s.strip(_JS_WS)


def js_len(s: str) -> int:
    """JS `string.length` counts UTF-16 code units (zod min/max use it)."""
    return len(s.encode("utf-16-le")) // 2


def _reject_constant(name: str) -> Any:
    raise ValueError(f"invalid JSON constant {name}")  # JSON.parse rejects NaN / Infinity


async def parse_json_body(request: Request) -> Any:
    """Legacy parseBody: any failure to parse (including an empty body) => 400 "Invalid JSON body"."""
    try:
        return json.loads((await request.body()).decode("utf-8"), parse_constant=_reject_constant)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ApiError(ErrorCode.BAD_REQUEST, "Invalid JSON body", 400) from exc


def _origin_of(scheme: str, host: str) -> str | None:
    """WHATWG `new URL(`${scheme}://${host}`).origin`, or None when the host is not a bare authority."""
    try:
        u = urlsplit(f"{scheme}://{host}")
        port = u.port
    except ValueError:
        return None
    if u.username or u.password or u.path not in ("", "/") or u.query or u.fragment or not u.hostname:
        return None
    name = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
    default = {"http": 80, "https": 443}.get(scheme)
    return f"{scheme}://{name}" + (f":{port}" if port is not None and port != default else "")


def has_trusted_origin(request: Request, configured_url: str | None) -> bool:
    """CSRF guard for cookie-authenticated mutations: the Origin header must equal NEXTAUTH_URL's origin or this
    request's own origin (legacy `requestOrigin`)."""
    origin = request.headers.get("origin")
    if not origin:
        return False
    configured = None
    if configured_url:
        parts = urlsplit(configured_url)
        configured = _origin_of(parts.scheme, parts.netloc)
    host = request.headers.get("host")
    own = _origin_of(request.url.scheme, host) if host is not None else f"{request.url.scheme}://{request.url.netloc}"
    return origin in (configured, own)


_JS_INT = re.compile(r"^[ \t\n\v\f\r]*([+-]?\d+)", re.ASCII)  # JS \d is ASCII-only


def js_parse_int(value: str | None, default: int) -> int:
    """`parseInt(value, 10)` for the digits it accepts ("5abc" -> 5, "2.9" -> 2); NaN falls back to `default`
    (legacy produced NaN and then a 500 from Prisma - deliberately not reproduced)."""
    m = _JS_INT.match(value or "")
    return int(m.group(1)) if m else default


def parse_pagination(request: Request) -> tuple[int, int]:
    """Legacy parsePagination: page >= 1, 1 <= pageSize <= 100, defaults 1 / 20. Returns (page, page_size)."""
    page = max(1, js_parse_int(request.query_params.get("page"), 1))
    page_size = min(100, max(1, js_parse_int(request.query_params.get("pageSize"), 20)))
    return page, page_size


_JS_NUMBER = re.compile(
    r"^(?:[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?|0[xX][0-9a-fA-F]+|0[oO][0-7]+|0[bB][01]+|[+-]?Infinity)$",
    re.ASCII,
)


def js_number(value: str) -> float:
    """JS `Number(string)`: "" -> 0, surrounding whitespace ignored, hex/octal/binary literals, otherwise NaN."""
    s = value.strip(_JS_WS)
    if s == "":
        return 0.0
    if not _JS_NUMBER.match(s):
        return float("nan")
    if s[:2] in ("0x", "0X"):
        return float(int(s, 16))
    if s[:2] in ("0o", "0O"):
        return float(int(s[2:], 8))
    if s[:2] in ("0b", "0B"):
        return float(int(s[2:], 2))
    return float(s.replace("Infinity", "inf"))


def is_safe_integer(x: float) -> bool:
    """JS `Number.isSafeInteger`."""
    return math.isfinite(x) and abs(x) <= 2**53 - 1 and x == int(x)


def from_dashboard(request: Request) -> bool:
    """True for calls made by the Next.js dashboard's API client (`X-Foundry-Client: dashboard`).
    The legacy server actions recorded a few extra side effects (activity rows, key-name sync) that the public REST
    routes never did; the goldens pin the REST behaviour, so those effects apply only when the dashboard asks."""
    return request.headers.get("x-foundry-client") == "dashboard"
