from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    """Platform identity.

    A custom user is declared before the first migration so identity can
    evolve without a later swap. Business authority does not live here: it
    comes from HQ permissions and country memberships added in later phases.
    """
