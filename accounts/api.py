from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework.throttling import AnonRateThrottle
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.views import TokenObtainPairView

from core.api import TokenObtainRateThrottle
from core.api_schema import APIErrorSerializer


@extend_schema_view(
    post=extend_schema(
        summary="Obtain a token pair",
        description="Use the access token as a bearer credential on API requests.",
        responses={
            200: TokenObtainPairSerializer,
            400: APIErrorSerializer,
            401: APIErrorSerializer,
            429: APIErrorSerializer,
        },
    )
)
class TokenObtainView(TokenObtainPairView):
    throttle_classes = [AnonRateThrottle, TokenObtainRateThrottle]
