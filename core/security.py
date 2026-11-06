"""Cabeceras de seguridad que pueden introducirse sin romper los scripts actuales."""

from django.conf import settings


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
