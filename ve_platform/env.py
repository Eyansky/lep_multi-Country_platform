"""Environment parsing for settings.

Settings call these small functions instead of branching at module level,
so each rule can be tested with different inputs without reloading
``settings.py``.
"""

from collections.abc import Mapping, MutableMapping
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured

DEVELOPMENT_SECRET_KEY = "development-only-key-change-before-deployment"
PUBLIC_DEVELOPMENT_KEYS = {
    DEVELOPMENT_SECRET_KEY,
    "development-only-replace-before-sharing-this-installation",
}
ONE_YEAR = 365 * 24 * 60 * 60
TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
FALSE_VALUES = frozenset({"0", "false", "no", "off"})


def load_env_file(path: Path, environ: MutableMapping[str, str]) -> None:
    """Copy ``KEY=VALUE`` lines from ``path`` into ``environ``.

    Variables already present in the process environment win, so container
    and CI settings override the local file. A missing file is ignored.
    """
    if not path.is_file():
        return
    for raw_line in path.read_text().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator:
            raise ImproperlyConfigured(f"{path}: expected KEY=VALUE, got {line!r}")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        environ.setdefault(key.strip(), value)


def get_str(environ: Mapping[str, str], name: str, default: str) -> str:
    return environ.get(name, default)


def get_bool(environ: Mapping[str, str], name: str, default: bool) -> bool:
    """Parse a boolean flag, failing closed on unrecognised values."""
    if name not in environ:
        return default
    value = environ[name].strip().lower()
    if value in TRUE_VALUES:
        return True
    if value in FALSE_VALUES:
        return False
    raise ImproperlyConfigured(f"{name} must be a boolean, got {environ[name]!r}")


def get_int(
    environ: Mapping[str, str], name: str, default: int, *, minimum: int
) -> int:
    """Parse a whole number of at least ``minimum``, failing closed otherwise."""
    if name not in environ:
        return default
    raw = environ[name].strip()
    if not (raw.isascii() and raw.isdigit()) or int(raw) < minimum:
        raise ImproperlyConfigured(
            f"{name} must be a whole number of at least {minimum}, "
            f"got {environ[name]!r}"
        )
    return int(raw)


def get_positive_int(environ: Mapping[str, str], name: str, default: int) -> int:
    return get_int(environ, name, default, minimum=1)


def proxy_ssl_header(trusted_proxy_count: int) -> tuple[str, str] | None:
    """Believe X-Forwarded-Proto only behind a proxy that sets it.

    A client could otherwise claim HTTPS over a plain connection.
    """
    if trusted_proxy_count:
        return ("HTTP_X_FORWARDED_PROTO", "https")
    return None


def get_list(environ: Mapping[str, str], name: str, default: str) -> list[str]:
    """Parse a comma-separated list, dropping blank entries."""
    raw = environ.get(name, default)
    return [item.strip() for item in raw.split(",") if item.strip()]


def database_config(environ: Mapping[str, str], base_dir: Path) -> dict:
    """Build the default database from ``DATABASE_URL``.

    Without ``DATABASE_URL`` the project falls back to a local SQLite file,
    which keeps a quick look possible without PostgreSQL.
    """
    default_url = f"sqlite:///{base_dir / 'db.sqlite3'}"
    url = environ.get("DATABASE_URL", "").strip() or default_url
    return dj_database_url.parse(url, conn_max_age=60, conn_health_checks=True)


def cache_config(environ: Mapping[str, str]) -> dict:
    """Build the cache that holds request-limit counters.

    With ``REDIS_URL`` every application process counts in one shared Redis.
    Without it each process keeps its own in-memory counters, which suits a
    single development server only.
    """
    url = environ.get("REDIS_URL", "").strip()
    if not url:
        return {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "lep",
        }
    return {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": url,
        "KEY_PREFIX": "lep",
        # Fail fast instead of holding requests when Redis is unreachable.
        "OPTIONS": {"socket_connect_timeout": 2, "socket_timeout": 2},
    }


def secret_key(environ: Mapping[str, str], debug: bool) -> str:
    """Return DJANGO_SECRET_KEY; only debug mode may fall back to a known key."""
    key = environ.get("DJANGO_SECRET_KEY", "").strip()
    if debug:
        return key or DEVELOPMENT_SECRET_KEY
    if not key or key in PUBLIC_DEVELOPMENT_KEYS:
        raise ImproperlyConfigured(
            "Set DJANGO_SECRET_KEY to a private key when DJANGO_DEBUG is off."
        )
    return key


def security_settings(environ: Mapping[str, str], debug: bool) -> dict:
    """HTTPS and cookie settings: on by default whenever debug mode is off.

    Redirects and HSTS can be tuned for a staged rollout; secure cookies
    cannot be turned off outside debug mode.
    """
    production = not debug
    hsts_seconds = get_int(
        environ,
        "DJANGO_SECURE_HSTS_SECONDS",
        ONE_YEAR if production else 0,
        minimum=0,
    )
    return {
        "SECURE_SSL_REDIRECT": get_bool(
            environ, "DJANGO_SECURE_SSL_REDIRECT", default=production
        ),
        "SECURE_HSTS_SECONDS": hsts_seconds,
        "SECURE_HSTS_INCLUDE_SUBDOMAINS": hsts_seconds > 0,
        "SESSION_COOKIE_SECURE": production,
        "CSRF_COOKIE_SECURE": production,
    }
