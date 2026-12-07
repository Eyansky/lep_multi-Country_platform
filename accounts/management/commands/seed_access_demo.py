from django.core.management.base import BaseCommand
from django.db import transaction

from accounts.management.demo import (
    WALKTHROUGH_USER,
    DemoPassword,
    add_demo_arguments,
    lock_demo_hq_group,
    locked_demo_user,
    prepare_demo_countries,
    require_demo_operator,
    restore_walkthrough_user,
    validate_demo_adoptions,
)


class Command(BaseCommand):
    help = "Prepare the local country-assignment walkthrough."

    def add_arguments(self, parser):
        add_demo_arguments(parser)

    def handle(self, *args, **options):
        with transaction.atomic():
            actor = require_demo_operator(options["operator"])
            password = DemoPassword()
            adoptions = validate_demo_adoptions(
                options["adopt_demo_user"], (WALKTHROUGH_USER,)
            )
            user, _ = locked_demo_user(
                WALKTHROUGH_USER, password, adopt=WALKTHROUGH_USER in adoptions
            )
            hq = lock_demo_hq_group()
            countries = prepare_demo_countries(actor)
            restore_walkthrough_user(
                actor=actor, user=user, hq=hq, westeros=countries["WES"]
            )

        self.stdout.write("demo_user is a Westeros country officer.")
        if password.generated:
            self.stdout.write(f"Generated demo_user password: {password.generated}")
