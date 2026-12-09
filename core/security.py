"""Cabeceras de seguridad que pueden introducirse sin romper los scripts actuales."""

from urllib.parse import unquote

from django.conf import settings
from django.http import HttpResponseNotFound


class LegacyPublicMediaBlockMiddleware:
    """Block legacy public /media URLs before Django can route them.

    This is defense in depth: Nginx/Traefik must independently block static
    delivery, because a reverse proxy can serve files without reaching Django.
    Private downloads continue to use /api/v1/private-media/.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = unquote(request.path_info).lower()
        if path == "/media" or path.startswith("/media/"):
            response = HttpResponseNotFound("Recurso no disponible.")
            response["Cache-Control"] = "private, no-store, max-age=0"
            response["X-Content-Type-Options"] = "nosniff"
            return response
        return self.get_response(request)


class ReportOnlyCSPMiddleware:
    """Emitir CSP para observación; revisar reportes antes de usar modo obligatorio."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        policy = getattr(settings, "CSP_REPORT_ONLY_POLICY", "")
        if policy and not response.has_header("Content-Security-Policy-Report-Only"):
            response["Content-Security-Policy-Report-Only"] = policy
        return response
