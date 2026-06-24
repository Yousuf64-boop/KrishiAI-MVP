"""
predictor/urls.py
=================
URL routing for the predictor app.

Routes:
    POST /predict  → crop recommendation
    POST /predict-live → live crop recommendation
    GET  /health   → model status check

These are included twice from the project root (see krishiai_backend/urls.py):
once at /api/v1/ (the versioned path new clients should use) and once at the
root for backward compatibility with the existing frontend. Plan to drop the
unversioned routes once all clients have migrated.
"""

from django.urls import path
from .views import predict, predict_live, health

urlpatterns = [
    path("predict", predict, name="predict"),
    path("predict-live", predict_live, name="predict_live"),
    path("health", health, name="health"),
]
