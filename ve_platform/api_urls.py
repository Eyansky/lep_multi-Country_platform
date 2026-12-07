from django.urls import path

from accounts.api import TokenObtainView
from countries.api import CountryDetailView, CountryListView
from records.api import RecordDetailView, RecordListCreateView

app_name = "api_v1"

urlpatterns = [
    path("auth/token/", TokenObtainView.as_view(), name="token-obtain"),
    path("countries/", CountryListView.as_view(), name="country-list"),
    path("countries/<int:pk>/", CountryDetailView.as_view(), name="country-detail"),
    path("records/", RecordListCreateView.as_view(), name="record-list"),
    path("records/<int:pk>/", RecordDetailView.as_view(), name="record-detail"),
]
