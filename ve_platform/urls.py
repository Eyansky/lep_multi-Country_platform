from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/", include("ve_platform.api_urls")),
    path("", include("core.urls")),
]
