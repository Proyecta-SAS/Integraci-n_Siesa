"""Single sign-on with the Avanzar Services Keycloak (OIDC Authorization Code + PKCE S256).

The flow follows the agreement with Avanzar Services:
- ``/portal/login`` and ``/auth/sso`` start the login; the final destination is
  fixed on the server and never read from the URL.
- ``/auth/callback`` validates state (bound to the browser), exchanges the code
  with ``client_secret_basic`` and validates the ID token (RS256 against the
  JWKS, exact ``iss``, ``aud``, ``exp``, ``nonce`` and ``email_verified``).
- Users are linked by ``iss`` + ``sub``; the verified e-mail is only used once,
  to associate an already authorized Siesa account. Nobody is created here.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass
from http.cookies import SimpleCookie
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request, urlopen

from .database import Database

STATE_COOKIE = "siesa_oidc"
STATE_COOKIE_PATH = "/auth/callback"
LOGIN_SECONDS = 10 * 60
CLOCK_LEEWAY = 60
JWKS_REFRESH_SECONDS = 60
METADATA_SECONDS = 60 * 60
MAX_RESPONSE_BYTES = 1024 * 1024
DESTINATIONS = ("portal", "siesa")
# DER prefix of DigestInfo for SHA-256 (RFC 8017, section 9.2, note 1).
SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")

Fetch = Callable[[str, "bytes | None", "dict[str, str]"], dict]


class OIDCError(Exception):
    """The login could not be completed. The message is safe to show to the user."""


class AccessDenied(OIDCError):
    """The identity is valid but the person is not authorized in Siesa."""


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(value: Any) -> bytes:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]*", value):
        raise OIDCError("Token no valido")
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def verify_rs256(signing_input: bytes, signature: bytes, modulus: int, exponent: int) -> bool:
    """RSASSA-PKCS1-v1_5 with SHA-256.

    The complete expected encoding is rebuilt and compared in constant time, so no
    part of the decrypted signature is parsed (avoids signature-forgery parsing bugs).
    """
    size = (modulus.bit_length() + 7) // 8
    if modulus.bit_length() < 2048 or exponent < 3 or exponent % 2 == 0 or len(signature) != size:
        return False
    value = int.from_bytes(signature, "big")
    if value >= modulus:
        return False
    encoded = pow(value, exponent, modulus).to_bytes(size, "big")
    payload = SHA256_DIGEST_INFO + hashlib.sha256(signing_input).digest()
    expected = b"\x00\x01" + b"\xff" * (size - len(payload) - 3) + b"\x00" + payload
    return hmac.compare_digest(encoded, expected)


def _allowed_url(url: Any) -> bool:
    parsed = urlparse(url) if isinstance(url, str) else None
    if not parsed or not parsed.netloc:
        return False
    return parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"})


def _http_fetch(url: str, data: bytes | None = None, headers: dict[str, str] | None = None) -> dict:
    request = Request(url, data=data, headers={"Accept": "application/json", **(headers or {})},
                      method="POST" if data is not None else "GET")
    try:
        with urlopen(request, timeout=10) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except HTTPError as error:
        raise OIDCError(f"Keycloak respondio HTTP {error.code}") from error
    except (URLError, TimeoutError, OSError) as error:
        raise OIDCError("No fue posible comunicarse con Keycloak") from error
    if len(body) > MAX_RESPONSE_BYTES:
        raise OIDCError("Respuesta de Keycloak demasiado grande")
    try:
        result = json.loads(body)
    except (ValueError, UnicodeError) as error:
        raise OIDCError("Respuesta de Keycloak no valida") from error
    if not isinstance(result, dict):
        raise OIDCError("Respuesta de Keycloak no valida")
    return result


@dataclass(frozen=True)
class OIDCConfig:
    issuer: str
    client_id: str
    client_secret: str
    redirect_uri: str
    portal_return_url: str = ""

    @classmethod
    def from_env(cls) -> "OIDCConfig | None":
        values = {name: os.getenv(env, "").strip() for name, env in (
            ("issuer", "OIDC_ISSUER"), ("client_id", "OIDC_CLIENT_ID"),
            ("client_secret", "OIDC_CLIENT_SECRET"), ("redirect_uri", "OIDC_REDIRECT_URI"),
            ("portal_return_url", "PORTAL_RETURN_URL"))}
        if not all(values[name] for name in ("issuer", "client_id", "client_secret", "redirect_uri")):
            return None
        config = cls(**values)
        config.validate()
        return config

    def validate(self) -> None:
        for name in ("issuer", "redirect_uri") + (("portal_return_url",) if self.portal_return_url else ()):
            if not _allowed_url(getattr(self, name)):
                raise ValueError(f"OIDC: {name} debe ser una URL HTTPS")


class OIDCClient:
    """Talks to Keycloak: discovery, authorization URL, token exchange and ID token validation."""

    def __init__(self, config: OIDCConfig, fetch: Fetch | None = None, now: Callable[[], float] = time.time):
        self.config = config
        self.fetch = fetch or _http_fetch
        self.now = now
        self._lock = threading.Lock()
        self._metadata: dict | None = None
        self._metadata_at = 0.0
        self._keys: dict[str, tuple[int, int]] = {}
        self._keys_at = 0.0

    def metadata(self) -> dict:
        with self._lock:
            if self._metadata and self.now() - self._metadata_at < METADATA_SECONDS:
                return self._metadata
        document = self.fetch(self.config.issuer.rstrip("/") + "/.well-known/openid-configuration", None, {})
        if document.get("issuer") != self.config.issuer:
            raise OIDCError("El issuer publicado por Keycloak no coincide con OIDC_ISSUER")
        for field in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            if not _allowed_url(document.get(field)):
                raise OIDCError(f"Configuracion de Keycloak sin {field} valido")
        with self._lock:
            self._metadata, self._metadata_at = document, self.now()
        return document

    def authorization_url(self, state: str, nonce: str, verifier: str) -> str:
        endpoint = self.metadata()["authorization_endpoint"]
        challenge = b64url_encode(hashlib.sha256(verifier.encode("ascii")).digest())
        query = urlencode({
            "response_type": "code", "client_id": self.config.client_id,
            "redirect_uri": self.config.redirect_uri, "scope": "openid email",
            "state": state, "nonce": nonce,
            "code_challenge": challenge, "code_challenge_method": "S256",
        })
        return endpoint + ("&" if "?" in endpoint else "?") + query

    def exchange(self, code: str, verifier: str) -> str:
        # client_secret_basic: both parts are form-urlencoded first (RFC 6749, 2.3.1).
        credentials = f"{quote(self.config.client_id, safe='')}:{quote(self.config.client_secret, safe='')}"
        response = self.fetch(self.metadata()["token_endpoint"], urlencode({
            "grant_type": "authorization_code", "code": code,
            "redirect_uri": self.config.redirect_uri, "code_verifier": verifier,
        }).encode("ascii"), {
            "Authorization": "Basic " + base64.b64encode(credentials.encode()).decode("ascii"),
            "Content-Type": "application/x-www-form-urlencoded",
        })
        token = response.get("id_token")
        if not isinstance(token, str) or not token:
            raise OIDCError("Keycloak no entrego un ID token")
        return token

    def _load_keys(self) -> None:
        document = self.fetch(self.metadata()["jwks_uri"], None, {})
        keys: dict[str, tuple[int, int]] = {}
        for jwk in document.get("keys", []) if isinstance(document.get("keys"), list) else []:
            if not isinstance(jwk, dict) or jwk.get("kty") != "RSA":
                continue
            if jwk.get("use", "sig") != "sig" or jwk.get("alg", "RS256") != "RS256":
                continue
            try:
                keys[str(jwk.get("kid", ""))] = (int.from_bytes(b64url_decode(jwk["n"]), "big"),
                                                 int.from_bytes(b64url_decode(jwk["e"]), "big"))
            except (KeyError, OIDCError, ValueError):
                continue
        with self._lock:
            self._keys, self._keys_at = keys, self.now()

    def _key(self, kid: str) -> tuple[int, int]:
        def find():
            with self._lock:
                if kid in self._keys:
                    return self._keys[kid]
                if not kid and len(self._keys) == 1:
                    return next(iter(self._keys.values()))
            return None
        key = find()
        # Unknown kid: Keycloak may have rotated keys. Refresh, but not on every request.
        if key is None and (not self._keys_at or self.now() - self._keys_at >= JWKS_REFRESH_SECONDS):
            self._load_keys()
            key = find()
        if key is None:
            raise OIDCError("La firma del token no corresponde a una llave de Keycloak")
        return key

    def validate_id_token(self, token: str, nonce: str) -> dict:
        parts = token.split(".") if isinstance(token, str) else []
        if len(parts) != 3:
            raise OIDCError("Token no valido")
        try:
            header = json.loads(b64url_decode(parts[0]))
            claims = json.loads(b64url_decode(parts[1]))
        except (ValueError, UnicodeError) as error:
            raise OIDCError("Token no valido") from error
        if not isinstance(header, dict) or not isinstance(claims, dict):
            raise OIDCError("Token no valido")
        if header.get("alg") != "RS256" or "crit" in header:
            raise OIDCError("Algoritmo de firma no permitido")
        modulus, exponent = self._key(str(header.get("kid", "")))
        if not verify_rs256(f"{parts[0]}.{parts[1]}".encode("ascii"), b64url_decode(parts[2]), modulus, exponent):
            raise OIDCError("Firma del token no valida")
        if claims.get("iss") != self.config.issuer:
            raise OIDCError("Issuer del token no valido")
        audience = claims.get("aud")
        audiences = [audience] if isinstance(audience, str) else audience if isinstance(audience, list) else []
        if self.config.client_id not in audiences:
            raise OIDCError("Audiencia del token no valida")
        if len(audiences) > 1 and claims.get("azp") != self.config.client_id:
            raise OIDCError("Audiencia del token no valida")
        now = self.now()
        expires = claims.get("exp")
        if isinstance(expires, bool) or not isinstance(expires, (int, float)) or expires <= now - CLOCK_LEEWAY:
            raise OIDCError("El token expiro")
        issued = claims.get("iat")
        if issued is not None and (isinstance(issued, bool) or not isinstance(issued, (int, float)) or issued > now + CLOCK_LEEWAY):
            raise OIDCError("Fecha del token no valida")
        if not isinstance(claims.get("nonce"), str) or not hmac.compare_digest(claims["nonce"], nonce):
            raise OIDCError("Nonce del token no valido")
        if not isinstance(claims.get("sub"), str) or not claims["sub"] or len(claims["sub"]) > 255:
            raise OIDCError("Token sin identificador de usuario")
        if claims.get("email_verified") is not True:
            raise AccessDenied("El correo de la cuenta Avanzar no esta verificado")
        return claims


class SSOLogin:
    """Login state (single use, bound to the browser) and the callback that opens the session."""

    def __init__(self, database: Database, auth, client: OIDCClient):
        self.db, self.auth, self.client = database, auth, client

    @property
    def config(self) -> OIDCConfig:
        return self.client.config

    @classmethod
    def from_env(cls, database: Database, auth) -> "SSOLogin | None":
        config = OIDCConfig.from_env()
        return cls(database, auth, OIDCClient(config)) if config else None

    def begin(self, destination: str) -> tuple[str, str]:
        if destination not in DESTINATIONS:
            raise ValueError("Destino no permitido")
        state, nonce, browser = (secrets.token_urlsafe(32) for _ in range(3))
        verifier = secrets.token_urlsafe(64)  # 86 characters, within PKCE's 43-128
        url = self.client.authorization_url(state, nonce, verifier)
        now = int(time.time())
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM oidc_logins WHERE expires_at<=?", (now,))
            conn.execute("""INSERT INTO oidc_logins(state_hash,browser_hash,code_verifier,nonce,destination,expires_at)
                VALUES(?,?,?,?,?,?)""", (digest(state), digest(browser), verifier, nonce, destination, now + LOGIN_SECONDS))
        return url, browser

    def complete(self, params: dict[str, list[str]], cookie_header: str) -> tuple[dict, str]:
        state = params.get("state", [""])[0]
        if not re.fullmatch(r"[A-Za-z0-9_-]{20,128}", state):
            raise OIDCError("La solicitud de inicio de sesion no es valida. Intenta nuevamente.")
        browser = ""
        try:
            cookie = SimpleCookie()
            cookie.load(cookie_header or "")
            browser = cookie[STATE_COOKIE].value if STATE_COOKIE in cookie else ""
        except Exception:
            browser = ""
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM oidc_logins WHERE state_hash=?", (digest(state),)).fetchone()
            # Single use: consumed before talking to Keycloak, whatever the outcome.
            conn.execute("DELETE FROM oidc_logins WHERE state_hash=?", (digest(state),))
        if (not row or row["expires_at"] <= int(time.time()) or not browser
                or not hmac.compare_digest(row["browser_hash"], digest(browser))):
            raise OIDCError("La solicitud de inicio de sesion expiro o no es valida. Intenta nuevamente.")
        if params.get("error"):
            raise OIDCError("Keycloak no completo el inicio de sesion")
        code = params.get("code", [""])[0]
        if not code or len(code) > 4096:
            raise OIDCError("Keycloak no entrego el codigo de autorizacion")
        claims = self.client.validate_id_token(self.client.exchange(code, row["code_verifier"]), row["nonce"])
        session = self.auth.sso_session(claims["iss"], claims["sub"], claims.get("email"))
        return session, row["destination"]

    def destination_url(self, destination: str) -> str:
        if destination == "portal" and self.config.portal_return_url:
            return self.config.portal_return_url
        return "/resumen"


def frame_ancestors() -> str:
    """Only the Avanzar Services portal may show Siesa inside an iframe."""
    parsed = urlparse(os.getenv("PORTAL_RETURN_URL", "").strip())
    if _allowed_url(parsed.geturl()) and re.fullmatch(r"[A-Za-z0-9.:-]+", parsed.netloc):
        return f"{parsed.scheme}://{parsed.netloc}"
    return "'none'"
