"""Settings for the test suite: production settings with faster hashing."""

from .settings import *  # noqa: F403

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# An isolated in-memory cache, so tests never count against, or clear, a
# Redis instance configured in the local .env file.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "lep-tests",
    }
}
