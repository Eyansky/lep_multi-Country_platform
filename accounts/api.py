from rest_framework.throttling import AnonRateThrottle
from rest_framework_simplejwt.views import TokenObtainPairView

from core.api import TokenObtainRateThrottle


class TokenObtainView(TokenObtainPairView):
    throttle_classes = [AnonRateThrottle, TokenObtainRateThrottle]
