"""Session cookie helpers. Port of src/lib/cookie-utils.ts `getCookieOptions`.

Flags are security-relevant: HttpOnly always, SameSite=Lax, Path=/, and Secure in production unless the operator
explicitly sets COOKIE_SECURE=false (HTTP-only deployments).
"""

from urllib.parse import quote

from fastapi import Response

from app.config import Settings

_URI_SAFE = "-_.!~*'()"  # JS encodeURIComponent leaves these (plus alphanumerics) alone
REFRESH_TOKEN_COOKIE_MAX_AGE = 30 * 24 * 3600  # 30 days default for the OIDC refresh cookie (slice 4)


def set_session_cookie(response: Response, settings: Settings, name: str, value: str, max_age: int) -> None:
    """Byte-compatible with Next's ResponseCookies: the value is encodeURIComponent-encoded and attributes come in
    Next's order. Starlette's own set_cookie would QUOTE values containing `:` or `/` (e.g. the issuer URL), and the
    Next middleware that still reads `oidc_issuer` / `oidc_client_id` does not strip quotes.
    """
    attrs = ["Path=/", f"Max-Age={max_age}"]
    if settings.cookie_secure:
        attrs.append("Secure")
    attrs += ["HttpOnly", "SameSite=lax"]
    response.headers.append("set-cookie", f"{name}={quote(value, safe=_URI_SAFE)}; {'; '.join(attrs)}")


def clear_session_cookie(response: Response, settings: Settings, name: str) -> None:
    set_session_cookie(response, settings, name, "", 0)
