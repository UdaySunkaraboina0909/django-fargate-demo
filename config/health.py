"""Health check for the load balancer.

It runs first in the middleware list because the ALB calls the task by its
private IP address, which is not in ALLOWED_HOSTS. Answering here keeps the
check working without opening ALLOWED_HOSTS to everything.
"""
from django.db import connection
from django.http import JsonResponse


class HealthCheckMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path == "/healthz":
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT 1")
            except Exception:
                return JsonResponse({"status": "error", "database": "unreachable"}, status=503)
            return JsonResponse({"status": "ok"})
        return self.get_response(request)
