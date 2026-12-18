import os
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BASE_DIR.parent.parent
DEBUG = os.getenv("DJANGO_DEBUG", "true").strip().lower() in {"1", "true", "yes"}
TAUSTE_MODE = os.getenv("TAUSTE_MODE", "feed")
if TAUSTE_MODE != "feed":
    raise RuntimeError("TAUSTE_MODE deve ser feed.")
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "local-only-change-this-key")
if not DEBUG and SECRET_KEY == "local-only-change-this-key":
    raise RuntimeError("DJANGO_SECRET_KEY precisa ser configurada fora do modo local.")
ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,api").split(",")
    if host.strip()
]
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.getenv("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "pricing.apps.PricingConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "pricing.middleware.SecurityHeadersMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "project.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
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
WSGI_APPLICATION = "project.wsgi.application"
ASGI_APPLICATION = "project.asgi.application"

database_url = os.getenv("DATABASE_URL", "").strip()
if not database_url:
    if not DEBUG:
        raise RuntimeError("DATABASE_URL do PostgreSQL precisa ser configurada em produção.")
    database_url = "postgresql://busca_preco:dev-only-change-me@localhost:5432/busca_preco"

database_config = dj_database_url.parse(
    database_url, conn_max_age=60, conn_health_checks=True, ssl_require=not DEBUG
)
if database_config["ENGINE"] != "django.db.backends.postgresql":
    raise RuntimeError("DATABASE_URL deve apontar para um banco PostgreSQL.")
DATABASES = {"default": database_config}

AUTH_USER_MODEL = "pricing.User"
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]

LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Sao_Paulo"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

SESSION_COOKIE_AGE = max(1, int(os.getenv("SESSION_COOKIE_AGE_DAYS", "30"))) * 24 * 60 * 60
SESSION_SAVE_EVERY_REQUEST = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SECURE = not DEBUG
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
X_FRAME_OPTIONS = "DENY"
SECURE_HSTS_SECONDS = 31_536_000 if not DEBUG else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
SECURE_HSTS_PRELOAD = not DEBUG

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.LimitOffsetPagination",
    "PAGE_SIZE": 50,
    "DEFAULT_THROTTLE_RATES": {
        "anon": "60/hour",
        "user": "1200/hour",
        "login": "30/hour",
        "live_search": "30/hour",
        "collection_trigger": "10/hour",
    },
    "EXCEPTION_HANDLER": "pricing.api_errors.api_exception_handler",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Busca-Preço API",
    "DESCRIPTION": "API interna para listas, mapeamentos e coleta de preços.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
}

PRICING_STALE_PRICE_HOURS = max(1, int(os.getenv("PRICING_STALE_PRICE_HOURS", "24")))
COLETA_INTERVALO_MIN_POR_HOST_SEGUNDOS = max(
    0.35, float(os.getenv("COLETA_INTERVALO_MIN_POR_HOST_SEGUNDOS", "0.35"))
)
CATALOG_SEARCH_PAGE_BUDGET = max(1, int(os.getenv("CATALOG_SEARCH_PAGE_BUDGET", "2")))
COLETA_PRAZO_MAXIMO_MINUTOS = max(1, int(os.getenv("COLETA_PRAZO_MAXIMO_MINUTOS", "90")))
PRICING_ENABLE_BROWSER_RENDERING = os.getenv(
    "PRICING_ENABLE_BROWSER_RENDERING", "false"
).strip().lower() in {"1", "true", "yes"}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"json": {"()": "pricing.logging.JsonFormatter"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "json"}},
    "root": {"handlers": ["console"], "level": os.getenv("LOG_LEVEL", "INFO")},
}
