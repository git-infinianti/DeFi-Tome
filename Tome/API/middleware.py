"""Headers that tell a client of the external API which version answered it."""
from . import openapi

PREFIX = '/api/v1/'


class ApiVersionMiddleware:
    """Adds API-Version to every answer under /api/v1/, the Companion API's included."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path.startswith(PREFIX):
            response['API-Version'] = openapi.MAJOR
        return response
