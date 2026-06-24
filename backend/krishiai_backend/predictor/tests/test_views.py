"""
predictor/tests/test_views.py
==============================
Tests for the /predict and /health endpoints.

Run with:
    cd backend/krishiai_backend
    python manage.py test predictor
"""

import json

from django.test import Client, TestCase


VALID_PAYLOAD = {
    "N": 90,
    "P": 42,
    "K": 43,
    "pH": 6.5,
    "temperature": 21,
    "rainfall": 200,
    "humidity": 82,
}


class HealthEndpointTests(TestCase):
    def setUp(self):
        self.client = Client()

    def test_health_returns_200_when_model_loaded(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["model_loaded"])
        self.assertTrue(data["encoder_loaded"])
        self.assertIn("crops", data)
        self.assertGreaterEqual(len(data["crops"]), 20)

    def test_health_available_at_versioned_path(self):
        response = self.client.get("/api/v1/health")
        self.assertEqual(response.status_code, 200)


class PredictEndpointTests(TestCase):
    def setUp(self):
        self.client = Client()

    def _post(self, payload, path="/predict"):
        return self.client.post(
            path, data=json.dumps(payload), content_type="application/json"
        )

    def test_valid_payload_returns_prediction(self):
        response = self._post(VALID_PAYLOAD)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("crop", data)
        self.assertIn("confidence", data)
        self.assertIn("alternatives", data)
        self.assertIn("feature_importance", data)
        self.assertIsInstance(data["crop"], str)
        self.assertGreater(data["confidence"], 0)
        self.assertLessEqual(data["confidence"], 100)

    def test_rice_like_conditions_predict_rice(self):
        # These values closely match the dataset's rice cluster, so the
        # model should recover "Rice" — this guards against e.g. accidentally
        # shuffling the feature order between the API and the trained model.
        response = self._post(VALID_PAYLOAD)
        data = response.json()
        self.assertEqual(data["crop"], "Rice")

    def test_feature_importance_keys_match_api_fields(self):
        response = self._post(VALID_PAYLOAD)
        data = response.json()
        expected_keys = {"N", "P", "K", "pH", "temperature", "rainfall", "humidity"}
        self.assertEqual(set(data["feature_importance"].keys()), expected_keys)

    def test_missing_field_returns_400(self):
        payload = dict(VALID_PAYLOAD)
        del payload["N"]
        response = self._post(payload)
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())

    def test_non_numeric_field_returns_400(self):
        payload = dict(VALID_PAYLOAD)
        payload["N"] = "not-a-number"
        response = self._post(payload)
        self.assertEqual(response.status_code, 400)

    def test_out_of_range_field_returns_400(self):
        payload = dict(VALID_PAYLOAD)
        payload["pH"] = 99  # valid range is 3.0-10.0
        response = self._post(payload)
        self.assertEqual(response.status_code, 400)
        self.assertIn("pH", response.json()["error"])

    def test_invalid_json_returns_400(self):
        response = self.client.post(
            "/predict", data="not-json", content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)

    def test_get_method_not_allowed(self):
        response = self.client.get("/predict")
        self.assertEqual(response.status_code, 405)

    def test_predict_available_at_versioned_path(self):
        response = self._post(VALID_PAYLOAD, path="/api/v1/predict")
        self.assertEqual(response.status_code, 200)

    def test_options_request_succeeds_for_cors_preflight(self):
        response = self.client.options("/predict")
        self.assertEqual(response.status_code, 200)
