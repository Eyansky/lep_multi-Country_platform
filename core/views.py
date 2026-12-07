from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render

from countries.policy import countries_with_roles


@login_required
def dashboard(request):
    return render(
        request,
        "core/dashboard.html",
        {"countries": countries_with_roles(request.user)},
    )


def health(request):
    return JsonResponse({"status": "ok"})
