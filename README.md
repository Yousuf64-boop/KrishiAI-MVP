# KrishiAI — Crop Recommendation Platform

Frontend (single-file HTML) + Backend (Django REST API) + ML Model (scikit-learn
RandomForest), trained on the real 2,200-row / 22-crop Crop Recommendation
dataset.

> **Note:** this is the production-hardened version of the project. See
> [What changed](#what-changed-from-the-original-prototype) below for a full
> diff of what was fixed and why.

## Project Structure

```
krishiAI/
│
├── frontend/
│   └── krishiai.html              ← open this in your browser
│
└── backend/
    ├── requirements.txt
    ├── .env.example                ← copy to .env for local config
    ├── Procfile                    ← for gunicorn-based PaaS deploys
    └── krishiai_backend/
        ├── manage.py
        ├── krishiai_backend/
        │   ├── settings.py         ← env-var driven, secure by default
        │   ├── urls.py              ← /api/v1/* + legacy unversioned routes
        │   └── wsgi.py
        └── predictor/
            ├── views.py             ← /predict and /health endpoints
            ├── urls.py
            ├── apps.py
            ├── train_model.py       ← run once to (re)generate pickle files
            ├── data/
            │   └── crop_recommendation.csv   ← real 2,200-row dataset
            ├── tests/
            │   └── test_views.py     ← 12 tests covering predict + health
            ├── crop_model.pkl        ← generated after training
            ├── label_encoder.pkl     ← generated after training
            └── model_metadata.json   ← accuracy/training info, read by /health
```

---

## How to Run Locally

### Step 1 — Install Python dependencies

```bash
cd backend
pip install -r requirements.txt --break-system-packages
# (omit the flag if you're using a virtualenv — recommended)
```

### Step 2 — Train the ML model

```bash
cd backend/krishiai_backend/predictor
python train_model.py
```

This loads `data/crop_recommendation.csv` (2,200 rows, 22 crops, no missing
values), trains a `RandomForestClassifier`, evaluates it with a held-out test
split AND 5-fold cross-validation, and saves `crop_model.pkl`,
`label_encoder.pkl`, and `model_metadata.json`.

Expected output: ~99% held-out accuracy, ~99.5% cross-validated accuracy.

### Step 3 — Apply migrations and start the dev server

```bash
cd backend/krishiai_backend
python manage.py migrate
python manage.py runserver
```

Server runs at **http://localhost:8000**. `manage.py runserver` is dev-only —
see [Deploying](#deploying-to-production) for real deployment.

### Step 4 — Open the frontend

```bash
open frontend/krishiai.html        # macOS
start frontend/krishiai.html       # Windows
xdg-open frontend/krishiai.html    # Linux
```

The "🌾 Crop AI" tab is backed by the live model. The "📊 Dashboard" and
"💰 Market" tabs intentionally show sample/illustrative data — this is labeled
in the UI — since real weather, satellite NDVI, and Agmarknet price feeds are
out of scope for this build.

---

## API Endpoints

Endpoints are available at two paths during a migration window:
- `/api/v1/predict`, `/api/v1/health` — **use these for new integrations**
- `/predict`, `/health` — kept for backward compatibility with the existing
  frontend; same behavior, no version prefix

### POST /api/v1/predict

**Request:**
```json
{
  "N": 90, "P": 42, "K": 43, "pH": 6.5,
  "temperature": 21, "rainfall": 200, "humidity": 82
}
```

**Response:**
```json
{
  "crop": "Rice",
  "confidence": 95.6,
  "alternatives": [
    {"crop": "Jute", "confidence": 4.4}
  ],
  "feature_importance": {
    "N": 0.10, "P": 0.15, "K": 0.18,
    "pH": 0.06, "temperature": 0.07,
    "rainfall": 0.23, "humidity": 0.22
  }
}
```

Valid input ranges (requests outside these return `400`):

| Field | Range |
|---|---|
| N | 0–200 |
| P | 0–200 |
| K | 0–250 |
| pH | 3.0–10.0 |
| temperature | −10–55 °C |
| rainfall | 0–5000 mm |
| humidity | 0–100 % |

Rate limited to **30 requests/minute per IP** by default (configurable via
`PREDICT_RATE_LIMIT`); exceeding it returns `429`.

### GET /api/v1/health

```json
{
  "status": "ok",
  "model_loaded": true,
  "encoder_loaded": true,
  "rate_limiting_enabled": true,
  "crops": ["Apple", "Banana", "Blackgram", "..." /* 22 total */],
  "model_metadata": {
    "trained_at_utc": "2026-06-21T14:47:22Z",
    "dataset_rows": 2200,
    "n_crops": 22,
    "cv_accuracy_mean": 0.9955,
    "held_out_test_accuracy": 0.9932
  }
}
```

---

## Crops the model can predict

Apple, Banana, Blackgram, Chickpea, Coconut, Coffee, Cotton, Grapes, Jute,
Kidney Beans, Lentil, Maize, Mango, Moth Beans, Mung Bean, Muskmelon, Orange,
Papaya, Pigeon Peas, Pomegranate, Rice, Watermelon (22 crops, 100 samples
each in the training data).

To add more crops: append rows with the same schema
(`N,P,K,temperature,humidity,ph,rainfall,label`) to
`predictor/data/crop_recommendation.csv`, re-run `train_model.py`, and
restart the server.

---

## How the frontend finds the backend

`frontend/krishiai.html` no longer hardcodes `localhost:8000`. It resolves
the backend URL in this order:

1. `?api=https://your-backend.com` query string param (quick manual testing)
2. `window.KRISHIAI_BACKEND_URL`, set via a small script tag before the main
   one — this is what you set when deploying:
   ```html
   <script>
     window.KRISHIAI_BACKEND_URL = "https://your-api-domain.com";
   </script>
   ```
3. Same-origin (`window.location.origin`) if not on localhost and no URL was
   configured — works if frontend and backend share a domain/reverse proxy
4. `http://localhost:8000` — local-dev fallback only

---

## How CORS is handled

CORS is handled **entirely** by `django-cors-headers` in `settings.py` — no
manual header-setting in views.py (the old version set headers in two places
that could silently drift out of sync).

- **Dev** (`DJANGO_DEBUG=True`, the default): all origins allowed, for
  convenience.
- **Production** (`DJANGO_DEBUG=False`): only origins listed in
  `CORS_ALLOWED_ORIGINS` are allowed. Set this to your real frontend
  domain(s) — see `.env.example`.

---

## Deploying to production

1. **Generate a real secret key:**
   ```bash
   python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
   ```
   The key previously committed to this repo is public on GitHub and must be
   treated as compromised — do not reuse it.

2. **Set environment variables** on your hosting platform (see
   `backend/.env.example` for the full list):
   - `DJANGO_SECRET_KEY` — the key from step 1
   - `DJANGO_DEBUG=False`
   - `DJANGO_ALLOWED_HOSTS` — your API's domain, e.g. `api.krishiai.com`
   - `CORS_ALLOWED_ORIGINS` — your frontend's exact domain(s)
   - `PREDICT_RATE_LIMIT` — optional, defaults to `30/m`

3. **Run with gunicorn, not `runserver`:**
   ```bash
   gunicorn krishiai_backend.wsgi:application --bind 0.0.0.0:$PORT --workers 3
   ```
   A `Procfile` is included for Render/Railway/Heroku-style platforms.

4. **Serve over HTTPS.** With `DJANGO_DEBUG=False`, the app enables HSTS,
   secure cookies, and SSL redirect automatically (see `settings.py`). Most
   PaaS providers terminate TLS for you — `SECURE_PROXY_SSL_HEADER` is
   already configured to trust their `X-Forwarded-Proto` header.

5. **Point the frontend at the live backend** via `window.KRISHIAI_BACKEND_URL`
   (see above), and host `krishiai.html` as a static file (Netlify, Vercel,
   GitHub Pages, S3, or served by Django's own static files).

6. **If you add user accounts or saved predictions**, migrate off SQLite to
   Postgres first — SQLite does not handle concurrent writes well under real
   traffic. The current API is stateless and doesn't need a database.

7. **Rate limiting note:** the default cache backend (`LocMemCache`) only
   rate-limits within a single process. If you run multiple gunicorn workers
   or multiple instances, point `CACHES` at Redis for limits to apply
   correctly across all of them.

---

## Running tests

```bash
cd backend/krishiai_backend
python manage.py test predictor
```

12 tests cover: valid predictions, correct crop recovery on known inputs,
feature-importance key correctness, missing/invalid/out-of-range field
rejection, malformed JSON handling, method restrictions, CORS preflight, and
both versioned/unversioned routes.

---

## What changed from the original prototype

| Area | Before | After |
|---|---|---|
| Training data | 60 hand-typed rows, 12 crops | Real 2,200-row dataset, 22 crops, ~99.5% CV accuracy |
| Frontend backend URL | Hardcoded `localhost:8000` | Configurable via `window.KRISHIAI_BACKEND_URL` / query param / same-origin |
| `SECRET_KEY` | Hardcoded in `settings.py`, committed to git | Loaded from `DJANGO_SECRET_KEY` env var; refuses to boot with the dev key if `DEBUG=False` |
| `DEBUG` | Always `True` | Defaults `True` locally, must be explicitly set `False` in prod via env var |
| `ALLOWED_HOSTS` | `["*"]` always | `"*"` only in dev; explicit list required in prod |
| CORS | Set manually in `views.py` AND via `django-cors-headers` (could drift) | Single source of truth: `django-cors-headers` only |
| Rate limiting | None | `django-ratelimit`, 30 req/min/IP on `/predict` by default, fails open if the package is missing |
| API versioning | None | `/api/v1/*` added; legacy unversioned routes kept for compatibility |
| Logging | Silent failures | Structured logging via Python `logging`, configured in `settings.py` |
| Tests | None | 12 tests covering predict/health correctness and validation |
| WSGI server | `runserver` only | `gunicorn` + `Procfile` added for production |
| HTTPS / security headers | None | HSTS, secure cookies, SSL redirect auto-enabled when `DEBUG=False` |
| Dashboard/Market data | Presented as "Live" | Clearly labeled "Sample data" / "Demo" in the UI |
| Voice input button | Implied real voice recognition (was a fake stub) | Honestly labeled "Try sample field data" |
| Financial projection | Covered only 12 crops, presented as fact | Covers all 22 crops, labeled "illustrative estimate, not model output" |
| `<script>` tag bug | A code comment contained a literal `</script>` string, which would have truncated the entire script block in real browsers | Fixed |

### Still worth doing before a large-scale public launch

- Source real, region-specific yield/cost data (e.g. Ministry of Agriculture
  CACP reports) instead of the static nationwide estimates in
  `getRecommendation()`.
- Wire the Market tab to a real feed (e.g. Agmarknet) if live prices matter
  to your users, or keep it clearly demo-only.
- Add request schema validation via Django REST Framework serializers as the
  API surface grows.
- Add i18n/regional language support — the target audience may be more
  comfortable in Hindi or other regional languages than English.
- Move to Postgres + Redis if/when you add user accounts, saved history, or
  run multiple backend instances.
