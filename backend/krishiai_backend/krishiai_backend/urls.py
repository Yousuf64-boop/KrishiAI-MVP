"""
krishiai_backend/urls.py
========================
Root URL configuration.

API endpoints are available at TWO paths during the migration window:

    /api/v1/predict   /api/v1/health   <- versioned, preferred for new clients
    /predict          /health          <- unversioned, kept for the existing
                                           frontend; deprecate once it's
                                           updated to call /api/v1/*

Versioning from day one means a future breaking change to the response shape
can ship as /api/v2/ without breaking every client already integrated against
/api/v1/.
"""

from django.urls import include, path

urlpatterns = [
    path("api/v1/", include("predictor.urls")),
    path("", include("predictor.urls")),  # TODO: remove once frontend uses /api/v1/
]
