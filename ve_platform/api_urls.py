from django.urls import path

from accounts.api import TokenObtainView
from countries.api import CountryDetailView, CountryListView

app_name = "api_v1"

urlpatterns = [
    path("auth/token/", TokenObtainView.as_view(), name="token-obtain"),
    path("countries/", CountryListView.as_view(), name="country-list"),
    path("countries/<int:pk>/", CountryDetailView.as_view(), name="country-detail"),
]
