from pathlib import Path

import pytest
from django.core.exceptions import ImproperlyConfigured

from ve_platform import env


class TestLoadEnvFile:
    def test_missing_file_is_ignored(self, tmp_path):
        environ = {}
        env.load_env_file(tmp_path / ".env", environ)
        assert environ == {}

    def test_parses_values_and_skips_comments_and_blank_lines(self, tmp_path):
        path = tmp_path / ".env"
        path.write_text(
            "# local settings\n"
            "\n"
            "DJANGO_DEBUG=False\n"
            ' DATABASE_URL = "postgresql://lep:secret@db:5432/lep" \n'
            "DJANGO_SECRET_KEY='quoted value'\n"
            "EMPTY=\n"
        )
        environ = {}
        env.load_env_file(path, environ)
        assert environ == {
            "DJANGO_DEBUG": "False",
            "DATABASE_URL": "postgresql://lep:secret@db:5432/lep",
            "DJANGO_SECRET_KEY": "quoted value",
            "EMPTY": "",
        }

    def test_process_environment_wins_over_file(self, tmp_path):
        path = tmp_path / ".env"
        path.write_text("DJANGO_DEBUG=True\n")
        environ = {"DJANGO_DEBUG": "False"}
        env.load_env_file(path, environ)
        assert environ == {"DJANGO_DEBUG": "False"}

    def test_line_without_separator_is_rejected(self, tmp_path):
        path = tmp_path / ".env"
        path.write_text("NOT_AN_ASSIGNMENT\n")
        with pytest.raises(ImproperlyConfigured, match="expected KEY=VALUE"):
            env.load_env_file(path, {})


class TestScalars:
    def test_get_str_uses_value_or_default(self):
        assert env.get_str({"NAME": "value"}, "NAME", "default") == "value"
        assert env.get_str({}, "NAME", "default") == "default"

    @pytest.mark.parametrize("raw", ["1", "true", "True", "YES", " on "])
    def test_get_bool_true_values(self, raw):
        assert env.get_bool({"FLAG": raw}, "FLAG", default=False) is True

    @pytest.mark.parametrize("raw", ["0", "false", "False", "no", "OFF"])
    def test_get_bool_false_values(self, raw):
        assert env.get_bool({"FLAG": raw}, "FLAG", default=True) is False

    def test_get_bool_default_when_absent(self):
        assert env.get_bool({}, "FLAG", default=True) is True
        assert env.get_bool({}, "FLAG", default=False) is False

    @pytest.mark.parametrize("raw", ["", "maybe", "2"])
    def test_get_bool_rejects_unknown_values(self, raw):
        with pytest.raises(ImproperlyConfigured, match="FLAG must be a boolean"):
            env.get_bool({"FLAG": raw}, "FLAG", default=True)

    def test_get_positive_int_uses_value_or_default(self):
        assert env.get_positive_int({"MINUTES": " 15 "}, "MINUTES", 10) == 15
        assert env.get_positive_int({}, "MINUTES", 10) == 10

    @pytest.mark.parametrize("raw", ["", "0", "-5", "1.5", "ten", "²"])
    def test_get_positive_int_rejects_other_values(self, raw):
        with pytest.raises(ImproperlyConfigured, match="MINUTES must be a whole"):
            env.get_positive_int({"MINUTES": raw}, "MINUTES", 10)

    def test_get_int_accepts_its_minimum(self):
        assert env.get_int({"PROXIES": "0"}, "PROXIES", 1, minimum=0) == 0
        assert env.get_int({}, "PROXIES", 1, minimum=0) == 1
        with pytest.raises(ImproperlyConfigured, match="at least 0, got '-1'"):
            env.get_int({"PROXIES": "-1"}, "PROXIES", 1, minimum=0)

    @pytest.mark.parametrize(
        ("count", "header"), [(0, None), (2, ("HTTP_X_FORWARDED_PROTO", "https"))]
    )
    def test_forwarded_scheme_is_trusted_only_behind_a_proxy(self, count, header):
        assert env.proxy_ssl_header(count) == header

    def test_get_list_strips_and_drops_blank_entries(self):
        environ = {"HOSTS": " a.example , ,b.example,"}
        assert env.get_list(environ, "HOSTS", "") == ["a.example", "b.example"]

    def test_get_list_default(self):
        assert env.get_list({}, "HOSTS", "localhost,127.0.0.1") == [
            "localhost",
            "127.0.0.1",
        ]


class TestDatabaseConfig:
    @pytest.mark.parametrize("environ", [{}, {"DATABASE_URL": "  "}])
    def test_falls_back_to_local_sqlite(self, environ):
        config = env.database_config(environ, Path("/srv/app"))
        assert config["ENGINE"] == "django.db.backends.sqlite3"
        assert config["NAME"] == "/srv/app/db.sqlite3"

    def test_reads_postgresql_url(self):
        environ = {"DATABASE_URL": "postgresql://lep:p%40ss@db.internal:5433/lep"}
        config = env.database_config(environ, Path("/srv/app"))
        assert config["ENGINE"] == "django.db.backends.postgresql"
        assert (config["NAME"], config["USER"], config["PASSWORD"]) == (
            "lep",
            "lep",
            "p@ss",
        )
        assert (config["HOST"], config["PORT"]) == ("db.internal", 5433)
        assert config["CONN_HEALTH_CHECKS"] is True


class TestCacheConfig:
    @pytest.mark.parametrize("environ", [{}, {"REDIS_URL": " "}])
    def test_falls_back_to_process_memory(self, environ):
        assert env.cache_config(environ) == {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "lep",
        }

    def test_reads_redis_url(self):
        config = env.cache_config({"REDIS_URL": "redis://cache.internal:6379/2"})
        assert config["BACKEND"] == "django.core.cache.backends.redis.RedisCache"
        assert config["LOCATION"] == "redis://cache.internal:6379/2"
        assert config["KEY_PREFIX"] == "lep"
        assert config["OPTIONS"]["socket_timeout"] == 2
