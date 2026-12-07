from django.urls import path

from core.api import TokenObtainView

app_name = "api_v1"

urlpatterns = [
    path("auth/token/", TokenObtainView.as_view(), name="token-obtain"),
]
