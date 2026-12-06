from django.test import TestCase
from django.urls import reverse


class HealthEndpointTests(TestCase):
    def test_health_endpoint_returns_ok(self):
        response = self.client.get(reverse("health"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})


class FoundationTests(TestCase):
    def test_dashboard_requires_login_and_renders(self):
        from django.contrib.auth import get_user_model

        import manage
        from ve_platform.asgi import application as asgi

        self.assertEqual(manage.__name__, "manage")
        from ve_platform.wsgi import application as wsgi

        self.assertTrue(callable(asgi) and callable(wsgi))
        self.assertEqual(self.client.get("/").status_code, 302)
        self.client.force_login(get_user_model().objects.create_user("viewer"))
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_measured_badge_and_stale_badge(self):
        import runpy
        import tempfile
        from contextlib import chdir
        from pathlib import Path
        from unittest.mock import patch

        from django.conf import settings

        from scripts.badge import main

        with tempfile.TemporaryDirectory() as directory:
            with chdir(directory):
                Path("docs").mkdir()
                Path("coverage-report.json").write_text(
                    '{"totals":{"percent_covered_display":"100.00"}}'
                )
                self.assertEqual(main([]), 0)
                self.assertEqual(main(["--check"]), 0)
                self.assertIn("100%", Path("docs/coverage.svg").read_text())
                Path("docs/coverage.svg").write_text("stale")
                with (
                    patch("sys.argv", ["badge", "--check"]),
                    self.assertRaises(SystemExit) as error,
                ):
                    runpy.run_path(
                        str(settings.BASE_DIR / "scripts/badge.py"), run_name="__main__"
                    )
                self.assertEqual(error.exception.code, 1)
