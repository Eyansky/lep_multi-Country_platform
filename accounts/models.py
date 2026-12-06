from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    """Application identity. Operational roles are scoped to country assignments."""
