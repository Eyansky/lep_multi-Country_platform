from django.utils.cache import add_never_cache_headers

API_PATH_PREFIX = "/api/"


class ApiNoStoreMiddleware:
    """Keep API responses, including tokens and errors, out of every cache."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path.startswith(API_PATH_PREFIX):
            add_never_cache_headers(response)
        return response
