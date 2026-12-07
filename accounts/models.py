from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """Platform identity.

    A custom user is declared before the first migration so identity can
    evolve without a later swap. Business authority does not live here: it
    comes from HQ permissions and country memberships added in later phases.
    """

    # Local fixture provenance, separate from business roles and operator grants.
    is_demo_account = models.BooleanField(default=False, editable=False)

    class Meta(AbstractUser.Meta):
        permissions = [("provision_platform", "Provision the platform")]


class CountryMembership(models.Model):
    class Role(models.TextChoices):
        ADMIN = "country_admin", "Country administrator"
        OFFICER = "country_officer", "Country officer"

    user = models.ForeignKey(User, related_name="memberships", on_delete=models.CASCADE)
    country = models.ForeignKey(
        "countries.Country", related_name="memberships", on_delete=models.PROTECT
    )
    role = models.CharField(max_length=20, choices=Role)
    is_active = models.BooleanField("Active", default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("user", "country"), name="one_membership_per_user_country"
            ),
            models.CheckConstraint(
                condition=models.Q(role__in=("country_admin", "country_officer")),
                name="valid_country_membership_role",
            ),
        ]
        indexes = [
            # A country's administrators or officers, as the directory filters
            # them. A user's own memberships are few, so the user foreign-key
            # index already serves the per-request access check.
            models.Index(fields=("country", "role"), name="mem_country_role_idx"),
        ]

    def __str__(self):
        return f"{self.user} · {self.country}"


class MembershipChange(models.Model):
    """History of each successful change to a country assignment.

    Operators provision assignments, and country administrators suspend or
    reactivate officers in their countries.
    """

    actor = models.ForeignKey(User, related_name="+", on_delete=models.PROTECT)
    membership = models.ForeignKey(
        CountryMembership, related_name="changes", on_delete=models.PROTECT
    )
    previous_role = models.CharField(
        max_length=20, choices=CountryMembership.Role, blank=True
    )
    previous_active = models.BooleanField(null=True)
    role = models.CharField(max_length=20, choices=CountryMembership.Role)
    is_active = models.BooleanField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.membership} · {self.get_role_display()}"
