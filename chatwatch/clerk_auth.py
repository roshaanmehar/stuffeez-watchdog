"""Verifying the Clerk session token the staff app sends.

The app signs people in with the retail system's Clerk instance and sends
``Authorization: Bearer <session token>`` (a short-lived RS256 JWT) with each
call. The token is checked here against Clerk's published keys:

* the signature, against the JWKS at ``https://<frontend api>/.well-known/jwks.json``;
* ``iss`` is that same frontend API, so a token from another Clerk instance fails;
* ``exp``/``nbf``, with a little leeway for phone clocks;
* ``azp`` (the page that asked for the token) is one of CLERK_AUTHORIZED_PARTIES
  when that list is set, so a token minted for the retail app's pages cannot be
  replayed here from elsewhere.

The frontend API host is encoded in the publishable key itself
(``pk_live_<base64 "clerk.stuffeez.pk$">``), so only that key is configured.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Any

import jwt


class AuthError(Exception):
    """The request carries no usable Clerk session."""


def frontend_api(publishable_key: str) -> str:
    """``pk_test_YnJhdmUt...JA`` -> ``brave-shrimp-8444.clerk.accounts.dev``."""
    try:
        encoded = publishable_key.split("_", 2)[2]
        decoded = base64.b64decode(encoded + "=" * (-len(encoded) % 4)).decode("utf-8")
    except (IndexError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError("CLERK_PUBLISHABLE_KEY is not a Clerk publishable key") from exc
    host = decoded.rstrip("$")
    if not host or "/" in host:
        raise ValueError("CLERK_PUBLISHABLE_KEY does not encode a frontend API host")
    return host


@dataclass
class ClerkVerifier:
    publishable_key: str
    authorized_parties: tuple[str, ...] = ()
    leeway_seconds: int = 30
    jwks_client: Any = None  # injectable for tests

    def __post_init__(self):
        self.issuer = "https://" + frontend_api(self.publishable_key)
        if self.jwks_client is None:
            self.jwks_client = jwt.PyJWKClient(self.issuer + "/.well-known/jwks.json", cache_keys=True, lifespan=3600)

    def verify(self, token: str) -> dict[str, Any]:
        try:
            key = self.jwks_client.get_signing_key_from_jwt(token).key
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                issuer=self.issuer,
                leeway=self.leeway_seconds,
                options={"require": ["exp", "iat", "sub", "iss"], "verify_aud": False},
            )
        except jwt.PyJWTError as exc:
            raise AuthError(f"invalid session token: {type(exc).__name__}") from exc
        if self.authorized_parties and claims.get("azp", "").rstrip("/") not in self.authorized_parties:
            raise AuthError("session token was issued for another site")
        return claims


def bearer(header: str | None) -> str:
    if not header or not header.lower().startswith("bearer "):
        raise AuthError("missing session token")
    return header[7:].strip()
