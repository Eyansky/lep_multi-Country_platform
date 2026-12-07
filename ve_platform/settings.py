import os
from datetime import timedelta
from pathlib import Path

from . import env

BASE_DIR = Path(__file__).resolve().parent.parent

# Real environment variables take precedence over values in a local .env file.
env.load_env_file(BASE_DIR / ".env", os.environ)

DEBUG = env.get_bool(os.environ, "DJANGO_DEBUG", default=True)
SECRET_KEY = env.secret_key(os.environ, DEBUG)
API_DOCS_ENABLED = env.get_bool(os.environ, "API_DOCS_ENABLED", default=True)
ALLOWED_HOSTS = env.get_list(os.environ, "DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost")

# Forwarding headers are trusted only when a controlled proxy in front of the
# app sets them. The count is how many such proxies append X-Forwarded-For.
TRUSTED_PROXY_COUNT = env.get_int(os.environ, "TRUSTED_PROXY_COUNT", 0, minimum=0)
SECURE_PROXY_SSL_HEADER = env.proxy_ssl_header(TRUSTED_PROXY_COUNT)

# HTTPS and cookies. With debug off, HTTP redirects to HTTPS, HSTS is sent
# and session and CSRF cookies travel over HTTPS only.
_security = env.security_settings(os.environ, DEBUG)
SECURE_SSL_REDIRECT = _security["SECURE_SSL_REDIRECT"]
SECURE_HSTS_SECONDS = _security["SECURE_HSTS_SECONDS"]
SECURE_HSTS_INCLUDE_SUBDOMAINS = _security["SECURE_HSTS_INCLUDE_SUBDOMAINS"]
SESSION_COOKIE_SECURE = _security["SESSION_COOKIE_SECURE"]
CSRF_COOKIE_SECURE = _security["CSRF_COOKIE_SECURE"]
# A load balancer may probe the health check over plain HTTP.
SECURE_REDIRECT_EXEMPT = [r"^health/$"]
# Browser origins allowed to send unsafe requests, e.g. https://lep.example.org.
CSRF_TRUSTED_ORIGINS = env.get_list(os.environ, "CSRF_TRUSTED_ORIGINS", "")
# HSTS preloading commits the domain to browser lists and is hard to undo.
# It is a deliberate opt-in outside this application.
SILENCED_SYSTEM_CHECKS = ["security.W021"]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    # Before the project apps, so accounts.admin can withdraw its admin pages.
    "rest_framework_simplejwt.token_blacklist",
    "drf_spectacular",
    "drf_spectacular_sidecar",
    "core",
    "accounts",
    "countries",
    "records",
    "reporting",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.ApiNoStoreMiddleware",
]

ROOT_URLCONF = "ve_platform.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        # Project-level overrides, such as the admin header, load first.
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "ve_platform.wsgi.application"
ASGI_APPLICATION = "ve_platform.asgi.application"

# Declared before the first migration; memberships arrive in a later migration.
AUTH_USER_MODEL = "accounts.User"

DATABASES = {"default": env.database_config(os.environ, BASE_DIR)}

# Request-limit counters; shared across processes when REDIS_URL is set.
CACHES = {"default": env.cache_config(os.environ)}

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"
    },
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Africa/Kigali"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
# collectstatic gathers project, admin and Swagger assets here for the proxy to serve.
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "login"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
        "core.authentication.CSRFSessionAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.IsAuthenticated",),
    "DEFAULT_PAGINATION_CLASS": "core.api.BusinessPagination",
    "DEFAULT_RENDERER_CLASSES": ("rest_framework.renderers.JSONRenderer",),
    "DEFAULT_PARSER_CLASSES": ("rest_framework.parsers.JSONParser",),
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_THROTTLE_CLASSES": (
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ),
    "DEFAULT_THROTTLE_RATES": {
        "anon": "30/minute",
        "user": "120/minute",
        "auth": "5/minute",
        "records_write": "30/minute",
        "dashboard": "60/minute",
    },
    # Zero: rate limits key on the peer address and ignore X-Forwarded-For.
    "NUM_PROXIES": TRUSTED_PROXY_COUNT,
    "EXCEPTION_HANDLER": "core.api.api_exception_handler",
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(
        minutes=env.get_positive_int(os.environ, "JWT_ACCESS_MINUTES", 10)
    ),
    "REFRESH_TOKEN_LIFETIME": timedelta(
        days=env.get_positive_int(os.environ, "JWT_REFRESH_DAYS", 1)
    ),
    # Each refresh returns a new refresh token; the one used is blacklisted.
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "LEP API",
    "DESCRIPTION": "Country access and beneficiary registration for the LEP platform.",
    "VERSION": "1.0.0",
    "COMPONENT_SPLIT_REQUEST": True,
    "SERVE_INCLUDE_SCHEMA": False,
    "SERVE_PERMISSIONS": ["core.api.DevelopmentDocsOnly"],
    "SWAGGER_UI_DIST": "SIDECAR",
    "SWAGGER_UI_FAVICON_HREF": "SIDECAR",
    "SWAGGER_UI_SETTINGS": {
        "deepLinking": True,
        "persistAuthorization": False,
        "validatorUrl": None,
    },
}

# Errors logged by the API (core.api) and Django reach the process output.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
}
