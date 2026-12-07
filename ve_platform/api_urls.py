from django.urls import path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from accounts.api import (
    OfficerReactivateView,
    OfficerSuspendView,
    TokenObtainView,
    TokenRefreshPairView,
    TokenRevokeView,
    UserDirectoryView,
)
from countries.api import CountryDetailView, CountryListView
from records.api import (
    RecordApproveView,
    RecordDetailView,
    RecordListCreateView,
    RecordRejectView,
)
from reporting.api import CountryDashboardView, LEPDashboardView

app_name = "api_v1"

urlpatterns = [
    path("auth/token/", TokenObtainView.as_view(), name="token-obtain"),
    path("auth/token/refresh/", TokenRefreshPairView.as_view(), name="token-refresh"),
    path("auth/token/blacklist/", TokenRevokeView.as_view(), name="token-blacklist"),
    path("countries/", CountryListView.as_view(), name="country-list"),
    path("countries/<int:pk>/", CountryDetailView.as_view(), name="country-detail"),
    path(
        "countries/<int:pk>/dashboard/",
        CountryDashboardView.as_view(),
        name="country-dashboard",
    ),
    path("dashboard/", LEPDashboardView.as_view(), name="dashboard"),
    path(
        "memberships/<int:pk>/suspend/",
        OfficerSuspendView.as_view(),
        name="membership-suspend",
    ),
    path(
        "memberships/<int:pk>/reactivate/",
        OfficerReactivateView.as_view(),
        name="membership-reactivate",
    ),
    path("records/", RecordListCreateView.as_view(), name="record-list"),
    path("records/<int:pk>/", RecordDetailView.as_view(), name="record-detail"),
    path(
        "records/<int:pk>/approve/",
        RecordApproveView.as_view(),
        name="record-approve",
    ),
    path("records/<int:pk>/reject/", RecordRejectView.as_view(), name="record-reject"),
    path("users/", UserDirectoryView.as_view(), name="user-directory"),
    path("schema/", SpectacularAPIView.as_view(), name="schema"),
    path(
        "docs/", SpectacularSwaggerView.as_view(url_name="api_v1:schema"), name="docs"
    ),
]
