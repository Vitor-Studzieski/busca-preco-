import os
import subprocess
import sys
from pathlib import Path


def load_database_settings(url, *, debug):
    env = os.environ.copy()
    env.update(
        DATABASE_URL=url,
        DJANGO_DEBUG=debug,
        DJANGO_SECRET_KEY="test-only-secret-key",
    )
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "from project.settings import DATABASES; print(DATABASES['default']['ENGINE'])",
        ],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_database_settings_accept_postgresql():
    result = load_database_settings("postgresql://user:pass@localhost:5432/test", debug="false")
    assert result.returncode == 0
    assert result.stdout.strip() == "django.db.backends.postgresql"


def test_database_settings_reject_sqlite():
    result = load_database_settings("sqlite:///local.sqlite3", debug="true")
    assert result.returncode != 0
    assert "DATABASE_URL deve apontar para um banco PostgreSQL" in result.stderr


def test_production_requires_database_url():
    result = load_database_settings("", debug="false")
    assert result.returncode != 0
    assert "DATABASE_URL do PostgreSQL precisa ser configurada" in result.stderr
