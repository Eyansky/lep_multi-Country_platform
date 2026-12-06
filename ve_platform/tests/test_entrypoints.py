import runpy
import sys
from pathlib import Path

from django.conf import settings

MANAGE = str(Path(settings.BASE_DIR) / "manage.py")


def test_wsgi_and_asgi_applications_load():
    from ve_platform.asgi import application as asgi_application
    from ve_platform.wsgi import application as wsgi_application

    assert callable(wsgi_application)
    assert callable(asgi_application)


def test_manage_runs_commands_as_a_script(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["manage.py", "check"])
    runpy.run_path(MANAGE, run_name="__main__")
    assert "System check identified no issues" in capsys.readouterr().out


def test_manage_does_nothing_when_imported():
    namespace = runpy.run_path(MANAGE, run_name="manage")
    assert "execute_from_command_line" not in namespace
