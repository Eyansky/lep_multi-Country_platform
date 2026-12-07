from rest_framework.generics import ListAPIView, RetrieveAPIView

from .models import Country
from .policy import countries_with_roles
from .serializers import CountryDetailSerializer, CountryListSerializer


class ScopedCountryQueryset:
    queryset = Country.objects.none()

    def get_queryset(self):
        return countries_with_roles(self.request.user)


class CountryListView(ScopedCountryQueryset, ListAPIView):
    serializer_class = CountryListSerializer


class CountryDetailView(ScopedCountryQueryset, RetrieveAPIView):
    serializer_class = CountryDetailSerializer

    def get_queryset(self):
        return super().get_queryset().select_related("config")
