"""
predictor/views.py
==================
Django views exposing the crop-recommendation API.

POST /predict
    Manual prediction with all 7 model features supplied directly.

POST /predict-live
    Live prediction with:
    {
        "lat": 22.57,
        "lon": 88.36,
        "N": 90,
        "P": 42,
        "K": 43
    }

    The backend auto-fetches:
    - pH from soil API
    - temperature from weather API
    - rainfall from weather API
    - humidity from weather API
    - rainfall_7day from weather service
    - satellite / NDVI health layer from satellite service

GET /health
    Model status / deployment metadata.
"""

import json
import logging
import pickle
import time
from pathlib import Path

import numpy as np
from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .services.crop_engine import build_live_features

logger = logging.getLogger("predictor")

# ─────────────────────────────────────────────────────────────────────────────
# Optional rate limiting — fails open if django-ratelimit isn't installed
# ─────────────────────────────────────────────────────────────────────────────
try:
    from django_ratelimit.decorators import ratelimit

    _RATELIMIT_AVAILABLE = True
except ImportError:
    _RATELIMIT_AVAILABLE = False

    def ratelimit(*args, **kwargs):  # no-op decorator fallback
        def decorator(view_func):
            return view_func
        return decorator

    logger.warning(
        "django-ratelimit is not installed — /predict and /predict-live will NOT be rate-limited. "
        "Run `pip install django-ratelimit` and add 'django_ratelimit' to "
        "INSTALLED_APPS before deploying publicly."
    )

# ─────────────────────────────────────────────────────────────────────────────
# Load model + encoder + metadata once at process startup
# ─────────────────────────────────────────────────────────────────────────────

BASE_DIR = Path(__file__).resolve().parent
MODEL_PATH = BASE_DIR / "crop_model.pkl"
ENCODER_PATH = BASE_DIR / "label_encoder.pkl"
METADATA_PATH = BASE_DIR / "model_metadata.json"


def _load_pickle(path: Path):
    if not path.exists():
        return None
    try:
        with open(path, "rb") as f:
            return pickle.load(f)
    except Exception:
        logger.exception("Failed to load pickle file at %s", path)
        return None


def _load_metadata(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        with open(path, "r") as f:
            return json.load(f)
    except Exception:
        logger.exception("Failed to load model metadata at %s", path)
        return {}


model = _load_pickle(MODEL_PATH)
encoder = _load_pickle(ENCODER_PATH)
model_metadata = _load_metadata(METADATA_PATH)

if model is None or encoder is None:
    logger.error(
        "Model or encoder not found. Run `python train_model.py` from the "
        "predictor/ directory before starting the server."
    )
else:
    logger.info(
        "Model loaded: %d crops, trained_at=%s, cv_accuracy=%s",
        len(encoder.classes_),
        model_metadata.get("trained_at_utc", "unknown"),
        model_metadata.get("cv_accuracy_mean", "unknown"),
    )

# Model training order:
# ["N", "P", "K", "ph", "temperature", "rainfall", "humidity"]
API_FIELD_TO_MODEL_FEATURE = [
    ("N", "N"),
    ("P", "P"),
    ("K", "K"),
    ("pH", "pH"),
    ("temperature", "temperature"),
    ("rainfall", "rainfall"),
    ("humidity", "humidity"),
]
API_FIELDS = [api_name for api_name, _ in API_FIELD_TO_MODEL_FEATURE]

VALID_RANGES = {
    "N": (0, 200),
    "P": (0, 200),
    "K": (0, 250),
    "pH": (3.0, 10.0),
    "temperature": (-10, 55),
    "rainfall": (0, 5000),
    "humidity": (0, 100),
}

PREDICT_RATE = getattr(settings, "PREDICT_RATE_LIMIT", "30/m")


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _display_name(crop_label: str) -> str:
    """Dataset labels are lowercase ('rice'); present them Title Case."""
    return crop_label.replace("_", " ").title()


def _error_response(status: int, message: str) -> JsonResponse:
    return JsonResponse({"error": message}, status=status)


def _client_ip(request) -> str:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "unknown")


def _safe_dict(value):
    return value if isinstance(value, dict) else {}


def _safe_list(value):
    return value if isinstance(value, list) else []


def _build_prediction(features_in_model_order: list) -> dict:
    """Run inference and return a structured prediction dict."""
    X = np.array([features_in_model_order])
    proba = model.predict_proba(X)[0]
    classes = encoder.classes_

    ranked = sorted(zip(classes, proba), key=lambda pair: pair[1], reverse=True)

    primary_crop, primary_conf = ranked[0]
    alternatives = [
        {"crop": _display_name(crop), "confidence": round(float(conf) * 100, 1)}
        for crop, conf in ranked[1:4]
        if conf > 0.01
    ]

    importances = getattr(model, "feature_importances_", [0] * len(API_FIELD_TO_MODEL_FEATURE))
    feature_importance = {
        api_name: round(float(imp), 4)
        for (api_name, _), imp in zip(API_FIELD_TO_MODEL_FEATURE, importances)
    }

    return {
        "crop": _display_name(primary_crop),
        "confidence": round(float(primary_conf) * 100, 1),
        "alternatives": alternatives,
        "feature_importance": feature_importance,
    }


def _build_live_response_payload(
    *,
    prediction: dict,
    lat: float,
    lon: float,
    live_bundle: dict,
    request_elapsed_ms: float,
) -> dict:
    """
    Build a dashboard-ready JSON response for /predict-live.
    """
    features = _safe_dict(live_bundle.get("features"))
    weather = _safe_dict(live_bundle.get("weather"))
    soil = _safe_dict(live_bundle.get("soil"))
    satellite = _safe_dict(live_bundle.get("satellite"))
    advisory = _safe_dict(live_bundle.get("advisory"))
    summary = _safe_dict(live_bundle.get("summary"))
    risk_flags = _safe_list(live_bundle.get("risk_flags"))

    rainfall_7day = live_bundle.get("rainfall_7day")
    if rainfall_7day is not None and "rainfall_7day" not in weather:
        weather["rainfall_7day"] = rainfall_7day

    return {
        **prediction,
        "mode": "live",
        "location": {
            "lat": lat,
            "lon": lon,
        },
        "live_inputs": features,
        "weather": weather,
        "soil": soil,
        "satellite": satellite,
        "advisory": advisory,
        "risk_flags": risk_flags,
        "summary": summary,
        "meta": {
            "response_time_ms": round(request_elapsed_ms, 2),
            "weather_source": weather.get("source"),
            "soil_source": soil.get("source"),
            "satellite_source": satellite.get("satellite_source"),
        },
        "note": (
            "temperature, humidity, rainfall, pH, and satellite field-health data "
            "were auto-fetched / generated by the live backend services."
        ),
    }


# ─────────────────────────────────────────────────────────────────────────────
# /predict endpoint
# ─────────────────────────────────────────────────────────────────────────────

@csrf_exempt
@require_http_methods(["POST", "OPTIONS"])
@ratelimit(key="ip", rate=PREDICT_RATE, method="POST", block=False)
def predict(request):
    """POST /predict — accepts all 7 model inputs directly."""

    if request.method == "OPTIONS":
        return JsonResponse({})

    if getattr(request, "limited", False):
        logger.warning("Rate limit exceeded for IP=%s", _client_ip(request))
        return _error_response(429, "Too many requests. Please slow down and try again shortly.")

    if model is None or encoder is None:
        return _error_response(
            503, "Model not available. The server administrator needs to run train_model.py."
        )

    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return _error_response(400, "Invalid JSON body.")

    if not isinstance(body, dict):
        return _error_response(400, "Request body must be a JSON object.")

    missing = [f for f in API_FIELDS if f not in body]
    if missing:
        return _error_response(400, f"Missing fields: {missing}")

    try:
        raw_values = {f: float(body[f]) for f in API_FIELDS}
    except (TypeError, ValueError) as exc:
        return _error_response(400, f"All fields must be numbers. {exc}")

    out_of_range = []
    for name, value in raw_values.items():
        lo, hi = VALID_RANGES[name]
        if not (lo <= value <= hi):
            out_of_range.append(f"{name}={value} (expected {lo}-{hi})")
    if out_of_range:
        return _error_response(400, f"Value(s) out of valid range: {'; '.join(out_of_range)}")

    features_in_model_order = [raw_values[api_name] for api_name, _ in API_FIELD_TO_MODEL_FEATURE]

    start = time.monotonic()
    try:
        result = _build_prediction(features_in_model_order)
    except Exception:
        logger.exception("Prediction failed for input=%s", raw_values)
        return _error_response(500, "Prediction failed due to an internal error.")
    elapsed_ms = (time.monotonic() - start) * 1000

    logger.info(
        "predict ip=%s crop=%s confidence=%.1f elapsed_ms=%.1f",
        _client_ip(request), result["crop"], result["confidence"], elapsed_ms,
    )

    return JsonResponse(result)


# ─────────────────────────────────────────────────────────────────────────────
# /predict-live endpoint
# ─────────────────────────────────────────────────────────────────────────────

@csrf_exempt
@require_http_methods(["POST", "OPTIONS"])
@ratelimit(key="ip", rate=PREDICT_RATE, method="POST", block=False)
def predict_live(request):
    """
    POST /predict-live

    Body:
    {
        "lat": 22.57,
        "lon": 88.36,
        "N": 90,
        "P": 42,
        "K": 43
    }

    Backend auto-fetches:
    - pH
    - temperature
    - rainfall
    - humidity
    - rainfall_7day
    - satellite / NDVI summary
    """

    if request.method == "OPTIONS":
        return JsonResponse({})

    if getattr(request, "limited", False):
        logger.warning("Rate limit exceeded for IP=%s", _client_ip(request))
        return _error_response(429, "Too many requests. Please slow down and try again shortly.")

    if model is None or encoder is None:
        return _error_response(
            503, "Model not available. The server administrator needs to run train_model.py."
        )

    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return _error_response(400, "Invalid JSON body.")

    if not isinstance(body, dict):
        return _error_response(400, "Request body must be a JSON object.")

    required_fields = ["lat", "lon", "N", "P", "K"]
    missing = [f for f in required_fields if f not in body]
    if missing:
        return _error_response(400, f"Missing fields: {missing}")

    try:
        lat = float(body["lat"])
        lon = float(body["lon"])
        N = float(body["N"])
        P = float(body["P"])
        K = float(body["K"])
    except (TypeError, ValueError) as exc:
        return _error_response(400, f"lat, lon, N, P, K must all be numbers. {exc}")

    # Coordinate validation
    if not (-90 <= lat <= 90):
        return _error_response(400, "lat must be between -90 and 90.")
    if not (-180 <= lon <= 180):
        return _error_response(400, "lon must be between -180 and 180.")

    # Validate manual NPK only
    for name, value in {"N": N, "P": P, "K": K}.items():
        lo, hi = VALID_RANGES[name]
        if not (lo <= value <= hi):
            return _error_response(400, f"{name}={value} is out of valid range ({lo}-{hi}).")

    # Build live features from weather + soil + satellite services
    try:
        live_bundle = build_live_features(lat=lat, lon=lon, N=N, P=P, K=K)
    except Exception as exc:
        logger.exception("Live feature build failed for lat=%s lon=%s", lat, lon)
        return _error_response(502, f"Failed to build live crop inputs: {exc}")

    features = _safe_dict(live_bundle.get("features"))

    # Validate fetched live values used by the ML model
    for name in ["pH", "temperature", "rainfall", "humidity"]:
        if name not in features:
            return _error_response(502, f"Live feature '{name}' was not returned by crop_engine.")
        value = features[name]
        lo, hi = VALID_RANGES[name]
        if not (lo <= value <= hi):
            return _error_response(
                502,
                f"Live data out of valid range: {name}={value} (expected {lo}-{hi})"
            )

    # IMPORTANT:
    # Model expects the 7 features in the exact order used during training:
    # N, P, K, ph, temperature, rainfall, humidity
    features_in_model_order = [
        features["N"],
        features["P"],
        features["K"],
        features["pH"],
        features["temperature"],
        features["rainfall"],
        features["humidity"],
    ]

    start = time.monotonic()
    try:
        result = _build_prediction(features_in_model_order)
    except Exception:
        logger.exception("Prediction failed for live features=%s", features)
        return _error_response(500, "Prediction failed due to an internal error.")
    prediction_elapsed_ms = (time.monotonic() - start) * 1000

    response_payload = _build_live_response_payload(
        prediction=result,
        lat=lat,
        lon=lon,
        live_bundle=live_bundle,
        request_elapsed_ms=prediction_elapsed_ms,
    )

    logger.info(
        "predict-live ip=%s crop=%s confidence=%.1f elapsed_ms=%.1f lat=%s lon=%s",
        _client_ip(request),
        result["crop"],
        result["confidence"],
        prediction_elapsed_ms,
        lat,
        lon,
    )

    return JsonResponse(response_payload)


# ─────────────────────────────────────────────────────────────────────────────
# /health endpoint
# ─────────────────────────────────────────────────────────────────────────────

def health(request):
    """GET /health — reports model status and basic deployment metadata."""
    payload = {
        "status": "ok" if (model is not None and encoder is not None) else "degraded",
        "model_loaded": model is not None,
        "encoder_loaded": encoder is not None,
        "rate_limiting_enabled": _RATELIMIT_AVAILABLE,
        "crops": [_display_name(c) for c in encoder.classes_] if encoder is not None else [],
        "model_metadata": {
            "trained_at_utc": model_metadata.get("trained_at_utc"),
            "dataset_rows": model_metadata.get("dataset_rows"),
            "n_crops": model_metadata.get("n_crops"),
            "cv_accuracy_mean": model_metadata.get("cv_accuracy_mean"),
            "held_out_test_accuracy": model_metadata.get("held_out_test_accuracy"),
        },
    }
    status_code = 200 if payload["status"] == "ok" else 503
    return JsonResponse(payload, status=status_code)