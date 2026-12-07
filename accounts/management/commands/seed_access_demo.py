from django.core.management.base import BaseCommand
from django.db import transaction

from accounts.management.demo import (
    DemoPassword,
    lock_demo_hq_group,
    locked_demo_user,
    prepare_demo_countries,
    require_demo_operator,
    restore_walkthrough_user,
)


class Command(BaseCommand):
    help = "Prepare the local country-assignment walkthrough."

    def add_arguments(self, parser):
        parser.add_argument(
            "--operator", required=True, help="Username of a platform operator"
        )

    def handle(self, *args, **options):
        with transaction.atomic():
            actor = require_demo_operator(options["operator"])
            password = DemoPassword()
            user = locked_demo_user("demo_user", password)
            hq = lock_demo_hq_group()
            countries = prepare_demo_countries(actor)
            restore_walkthrough_user(
                actor=actor, user=user, hq=hq, westeros=countries["WES"]
            )

        self.stdout.write("demo_user is a Westeros country officer.")
        if password.generated:
            self.stdout.write(f"Generated demo_user password: {password.generated}")
