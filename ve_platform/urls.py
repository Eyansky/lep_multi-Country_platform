from django.contrib import admin
from django.urls import include, path

# Outside the API views, unknown and failing /api/ paths still get JSON.
handler404 = "core.views.page_not_found"
handler500 = "core.views.server_error"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/", include("ve_platform.api_urls")),
    path("", include("core.urls")),
]
