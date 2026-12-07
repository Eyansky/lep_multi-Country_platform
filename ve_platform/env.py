"""Environment parsing for settings.

Settings call these small functions instead of branching at module level,
so each rule can be tested with different inputs without reloading
``settings.py``.
"""

from collections.abc import Mapping, MutableMapping
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured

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


def get_positive_int(environ: Mapping[str, str], name: str, default: int) -> int:
    """Parse a whole number of at least 1, failing closed on anything else."""
    if name not in environ:
        return default
    raw = environ[name].strip()
    if not (raw.isascii() and raw.isdigit()) or int(raw) < 1:
        raise ImproperlyConfigured(
            f"{name} must be a whole number of at least 1, got {environ[name]!r}"
        )
    return int(raw)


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
