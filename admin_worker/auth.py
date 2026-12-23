from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Mapping, Protocol

import jwt

ROLES = frozenset(
    {
        "media_editor",
        "content_approver",
        "administrator",
        "developer",
        "automation",
    }
)

PRODUCTION_ENVIRONMENTS = frozenset({"production", "preview", "staging"})
CLOUDFLARE_MARKERS = (
    "CF_PAGES",
    "CF_WORKERS",
    "CF_PAGES_BRANCH",
    "CF_ACCESS_AUD",
    "CF_ACCESS_TEAM_DOMAIN",
)


class ConfigurationError(RuntimeError):
    pass


class MockAuthForbidden(ConfigurationError):
    pass


class AuthError(Exception):
    status = 401
    code = "unauthorized"

    def __init__(self, message: str = "Authentication failed.") -> None:
        super().__init__(message)
        self.message = message


class ForbiddenError(AuthError):
    status = 403
    code = "forbidden"

    def __init__(self, message: str = "Access denied.") -> None:
        super().__init__(message)


@dataclass(frozen=True)
class Identity:
    email: str
    role: str
    subject: str
    session_id: str


class JwksProvider(Protocol):
    def get_key(self, kid: str) -> dict | None: ...


class StaticJwksProvider:
    def __init__(self, keys: Mapping[str, Mapping[str, object]]) -> None:
        self._keys = {kid: dict(value) for kid, value in keys.items()}

    def get_key(self, kid: str) -> dict | None:
        key = self._keys.get(kid)
        return dict(key) if key else None


class HttpJwksProvider:
    def __init__(self, url: str, timeout: float = 5.0, ttl: float = 300.0) -> None:
        self.url = url
        self.timeout = timeout
        self.ttl = ttl
        self._lock = threading.Lock()
        self._keys: dict[str, dict] = {}
        self._expires_at = 0.0

    def _refresh(self) -> None:
        request = urllib.request.Request(
            self.url,
            headers={"Accept": "application/json", "User-Agent": "divine-river-admin/1.0"},
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        keys = payload.get("keys")
        if not isinstance(keys, list):
            raise AuthError("Cloudflare Access JWKS response is invalid.")
        refreshed: dict[str, dict] = {}
        for item in keys:
            if isinstance(item, dict) and isinstance(item.get("kid"), str):
                refreshed[item["kid"]] = item
        self._keys = refreshed
        self._expires_at = time.monotonic() + self.ttl

    def get_key(self, kid: str) -> dict | None:
        with self._lock:
            if time.monotonic() >= self._expires_at:
                self._refresh()
            key = self._keys.get(kid)
        return dict(key) if key else None


@dataclass(frozen=True)
class AdminConfig:
    environment: str = "local"
    auth_mode: str = "cloudflare"
    access_issuer: str | None = None
    access_audience: str | None = None
    jwks_provider: JwksProvider | None = None
    jwks_url: str | None = None
    role_map: Mapping[str, str] = field(default_factory=dict)
    csrf_secret: str = ""
    source_revision: str = ""
    allowed_origin: str | None = None
    repository: str = ""
    base_branch: str = "joels-branch"
    github_app_id: str = ""
    github_installation_id: str = ""
    github_private_key: str = ""
    audit_path: str | None = None
    data_dir: str = ""
    database_path: str | None = None
    private_media_dir: str | None = None
    gallery_backup_root: str | None = None
    gallery_cleanup_days: int = 90
    gallery_max_file_bytes: int = 10 * 1024 * 1024
    gallery_max_total_bytes: int = 50 * 1024 * 1024
    gallery_max_dimension: int = 12000
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "AdminConfig":
        env = dict(os.environ if environ is None else environ)
        role_map: dict[str, str] = {}
        raw_roles = env.get("ADMIN_ROLE_MAP", "{}").strip() or "{}"
        try:
            parsed = json.loads(raw_roles)
        except json.JSONDecodeError as exc:
            raise ConfigurationError("ADMIN_ROLE_MAP must be valid JSON.") from exc
        if not isinstance(parsed, dict):
            raise ConfigurationError("ADMIN_ROLE_MAP must be a JSON object.")
        for email, role in parsed.items():
            if isinstance(email, str) and isinstance(role, str):
                role_map[email.strip().casefold()] = role.strip().lower()

        jwks_url = env.get("CF_ACCESS_JWKS_URL", "").strip()
        team_domain = env.get("CF_ACCESS_TEAM_DOMAIN", "").strip()
        if not jwks_url and team_domain:
            team_domain = team_domain.removeprefix("https://").removeprefix("http://")
            jwks_url = f"https://{team_domain}/cdn-cgi/access/certs"

        source_revision = (
            env.get("ADMIN_SOURCE_REVISION", "").strip()
            or env.get("GITHUB_SHA", "").strip()
            or env.get("CF_PAGES_COMMIT_SHA", "").strip()
        )

        def positive_int(name: str, default: int) -> int:
            raw = env.get(name, "").strip()
            if not raw:
                return default
            try:
                value = int(raw)
            except ValueError as exc:
                raise ConfigurationError(f"{name} must be an integer.") from exc
            if value <= 0:
                raise ConfigurationError(f"{name} must be positive.")
            return value

        return cls(
            environment=env.get("ADMIN_ENV", "local").strip().lower(),
            auth_mode=env.get("ADMIN_AUTH_MODE", "cloudflare").strip().lower(),
            access_issuer=env.get("CF_ACCESS_ISSUER", "").strip() or None,
            access_audience=env.get("CF_ACCESS_AUD", "").strip() or None,
            jwks_url=jwks_url or None,
            role_map=role_map,
            csrf_secret=env.get("ADMIN_CSRF_SECRET", ""),
            source_revision=source_revision,
            allowed_origin=env.get("ADMIN_ALLOWED_ORIGIN", "").strip() or None,
            repository=env.get("ADMIN_GITHUB_REPOSITORY", "").strip(),
            base_branch=env.get("ADMIN_BASE_BRANCH", "joels-branch").strip() or "joels-branch",
            github_app_id=env.get("GITHUB_APP_ID", "").strip(),
            github_installation_id=env.get("GITHUB_APP_INSTALLATION_ID", "").strip(),
            github_private_key=env.get("GITHUB_APP_PRIVATE_KEY", "").replace("\\n", "\n").strip(),
            audit_path=env.get("ADMIN_AUDIT_PATH", "").strip() or None,
            data_dir=env.get("ADMIN_DATA_DIR", "admin_data").strip() or "admin_data",
            database_path=env.get("ADMIN_DB_PATH", "").strip() or None,
            private_media_dir=env.get("ADMIN_PRIVATE_MEDIA_DIR", "").strip() or None,
            gallery_backup_root=(
                env.get("ADMIN_GALLERY_BACKUP_ROOT", "").strip()
                or env.get("ADMIN_GALLERY_STORAGE_ROOT", "").strip()
                or None
            ),
            gallery_cleanup_days=max(90, positive_int("ADMIN_GALLERY_CLEANUP_DAYS", 90)),
            gallery_max_file_bytes=positive_int("ADMIN_GALLERY_MAX_FILE_BYTES", 10 * 1024 * 1024),
            gallery_max_total_bytes=positive_int("ADMIN_GALLERY_MAX_TOTAL_BYTES", 50 * 1024 * 1024),
            gallery_max_dimension=positive_int("ADMIN_GALLERY_MAX_DIMENSION", 12000),
        )


def _mock_environment(environ: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if environ is None else environ


def guard_mock_auth(config: AdminConfig, environ: Mapping[str, str] | None = None) -> None:
    env = _mock_environment(environ)
    if config.environment not in {"local", "test"}:
        raise MockAuthForbidden("Mock authentication is restricted to local testing.")
    for name in ("ADMIN_ENV", "ENV", "APP_ENV"):
        value = env.get(name, "").strip().lower()
        if value in PRODUCTION_ENVIRONMENTS:
            raise MockAuthForbidden("Mock authentication is restricted to local testing.")
    if env.get("ADMIN_ENV", "").strip().lower() not in {"local", "test"}:
        raise MockAuthForbidden(
            "Mock authentication requires an explicit ADMIN_ENV of 'local' or 'test'."
        )
    for marker in CLOUDFLARE_MARKERS:
        if env.get(marker):
            raise MockAuthForbidden("Mock authentication is not allowed in Cloudflare environments.")


def _header(headers: Mapping[str, str], name: str) -> str | None:
    wanted = name.casefold()
    for key, value in headers.items():
        if key.casefold() == wanted:
            return value
    return None


def _bearer(headers: Mapping[str, str]) -> str | None:
    value = _header(headers, "Authorization")
    if not value:
        return None
    scheme, _, token = value.partition(" ")
    if scheme.casefold() != "bearer" or not token.strip():
        return None
    return token.strip()


def _identity_from_claims(config: AdminConfig, claims: Mapping[str, object]) -> Identity:
    email_value = claims.get("email")
    subject_value = claims.get("sub")
    if not isinstance(email_value, str) or not email_value.strip():
        raise AuthError("The access token does not contain an email claim.")
    if not isinstance(subject_value, str) or not subject_value.strip():
        raise AuthError("The access token does not contain a subject claim.")
    email = email_value.strip().casefold()
    role = config.role_map.get(email)
    if not role:
        raise ForbiddenError("This email is not authorised for admin access.")
    if role not in ROLES:
        raise ForbiddenError("This account has no valid admin role.")
    session_id = claims.get("jti")
    if not isinstance(session_id, str) or not session_id:
        session_id = subject_value
    return Identity(email=email, role=role, subject=subject_value, session_id=session_id)


class CloudflareAccessAuthenticator:
    def __init__(self, config: AdminConfig) -> None:
        self.config = config
        if config.jwks_provider is not None:
            self._jwks: JwksProvider | None = config.jwks_provider
        elif config.jwks_url:
            self._jwks = HttpJwksProvider(config.jwks_url)
        else:
            self._jwks = None

    def _provider(self) -> JwksProvider:
        if self._jwks is None:
            raise ConfigurationError("Cloudflare Access JWKS configuration is missing.")
        return self._jwks

    def authenticate(
        self,
        headers: Mapping[str, str],
        environ: Mapping[str, str] | None = None,
    ) -> Identity:
        if not self.config.access_issuer or not self.config.access_audience:
            raise ConfigurationError("Cloudflare Access issuer and audience are required.")
        token = _header(headers, "Cf-Access-Jwt-Assertion") or _bearer(headers)
        if not token:
            raise AuthError("A Cloudflare Access token is required.")
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise AuthError("The access token is malformed.") from exc
        if header.get("alg") != "RS256":
            raise AuthError("The access token algorithm is not allowed.")
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise AuthError("The access token key identifier is missing.")
        try:
            jwk = self._provider().get_key(kid)
        except AuthError:
            raise
        except Exception as exc:
            raise AuthError("Cloudflare Access signing keys are unavailable.") from exc
        if not jwk:
            raise AuthError("The access token signing key is unknown.")
        try:
            key = jwt.PyJWK(jwk).key
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self.config.access_audience,
                issuer=self.config.access_issuer,
                leeway=30,
                options={
                    "require": ["exp", "iat", "iss", "aud"],
                    "verify_aud": True,
                    "verify_iss": True,
                    "verify_exp": True,
                    "verify_signature": True,
                },
            )
        except jwt.PyJWTError as exc:
            raise AuthError("The access token is invalid or expired.") from exc
        return _identity_from_claims(self.config, claims)


class MockAuthenticator:
    def __init__(self, config: AdminConfig, environ: Mapping[str, str] | None = None) -> None:
        guard_mock_auth(config, environ)
        self.config = config

    def authenticate(
        self,
        headers: Mapping[str, str],
        environ: Mapping[str, str] | None = None,
    ) -> Identity:
        guard_mock_auth(self.config, environ)
        email_value = _header(headers, "X-Mock-Email")
        if not email_value or not email_value.strip():
            raise AuthError("A mock email header is required.")
        email = email_value.strip().casefold()
        role = self.config.role_map.get(email)
        if not role:
            raise ForbiddenError("This email is not authorised for admin access.")
        if role not in ROLES:
            raise ForbiddenError("This account has no valid admin role.")
        subject = f"mock:{email}"
        session_id = hashlib.sha256(subject.encode("utf-8")).hexdigest()[:32]
        return Identity(email=email, role=role, subject=subject, session_id=session_id)


def build_authenticator(
    config: AdminConfig,
    environ: Mapping[str, str] | None = None,
) -> CloudflareAccessAuthenticator | MockAuthenticator:
    mode = config.auth_mode.strip().lower()
    if mode == "mock":
        return MockAuthenticator(config, environ)
    if mode == "cloudflare":
        return CloudflareAccessAuthenticator(config)
    raise ConfigurationError("ADMIN_AUTH_MODE must be 'cloudflare' or 'mock'.")


class CsrfProtector:
    def __init__(self, config: AdminConfig) -> None:
        if len(config.csrf_secret) < 16:
            raise ConfigurationError("ADMIN_CSRF_SECRET must be at least 16 characters.")
        self.config = config
        self._secret = config.csrf_secret.encode("utf-8")

    def _signature(self, identity: Identity, expires_at: int) -> str:
        payload = f"{identity.session_id}\n{identity.email}\n{expires_at}".encode("utf-8")
        return hmac.new(self._secret, payload, hashlib.sha256).hexdigest()

    def issue(self, identity: Identity) -> str:
        expires_at = int(self.config.clock().timestamp()) + 3600
        return f"{expires_at}.{self._signature(identity, expires_at)}"

    def verify(self, token: str | None, identity: Identity) -> bool:
        if not token:
            return False
        expires_raw, separator, signature = token.partition(".")
        if not separator or not expires_raw.isdigit() or not signature:
            return False
        expires_at = int(expires_raw)
        if expires_at <= int(self.config.clock().timestamp()):
            return False
        expected = self._signature(identity, expires_at)
        return hmac.compare_digest(signature, expected)


def check_origin(config: AdminConfig, headers: Mapping[str, str]) -> None:
    if not config.allowed_origin:
        return
    origin = _header(headers, "Origin")
    if origin and origin.rstrip("/") != config.allowed_origin.rstrip("/"):
        raise ForbiddenError("The request origin is not allowed.")
