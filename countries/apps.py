from django.apps import AppConfig
from django.apps import apps as global_apps
from django.db.models.signals import post_migrate

HQ_GROUP = "LEP Administrators"
HQ_PERMISSION_CODENAME = "view_all_countries"
HQ_PERMISSION = f"countries.{HQ_PERMISSION_CODENAME}"


def setup_hq_group(sender, *, using, apps=global_apps, **kwargs):
    permission_model = apps.get_model("auth", "Permission")
    permission = (
        permission_model.objects.using(using)
        .filter(
            content_type__app_label=sender.label,
            content_type__model="country",
            codename=HQ_PERMISSION_CODENAME,
        )
        .first()
    )
    if permission is not None:
        group_model = apps.get_model("auth", "Group")
        group, _ = group_model.objects.using(using).get_or_create(name=HQ_GROUP)
        group.permissions.add(permission)


class CountriesConfig(AppConfig):
    name = "countries"

    def ready(self):
        post_migrate.connect(setup_hq_group, sender=self)
