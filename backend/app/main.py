import json
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="EuroTech Hackathon API")

# Repo root: backend/app/main.py -> parents[2]
REPO_ROOT = Path(__file__).resolve().parents[2]
PREDICTIONS_FILE = REPO_ROOT / "data" / "processed" / "predictions" / "latest.json"


def _load_predictions() -> dict:
    if not PREDICTIONS_FILE.exists():
        raise HTTPException(
            status_code=503,
            detail="No forecast available yet. Run scripts/realtime_inference.py first.",
        )
    return json.loads(PREDICTIONS_FILE.read_text(encoding="utf-8"))

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/risk")
def get_risk():
    return {
        "risk_level": "medium",
        "score": 62,
        "summary": "Demo risk score based on placeholder data.",
        "reasons": [
            "Recent increase in reported cases",
            "Nearby vulnerable population",
            "Limited local capacity",
        ],
    }


@app.get("/forecast")
def get_forecast():
    """Latest per-hospital A&E pressure forecast (Layer 1 output).

    Produced by scripts/realtime_inference.py from the real HK HA A&E feed.
    Wait-time data is real; the forecast is a model prediction with empirical
    confidence intervals.
    """
    return _load_predictions()


@app.get("/forecast/hospitals")
def list_forecast_hospitals():
    data = _load_predictions()
    return {
        "generated_at_utc": data.get("generated_at_utc"),
        "source_update_time": data.get("source_update_time"),
        "hospitals": [h["hospital"] for h in data.get("hospitals", [])],
    }


@app.get("/forecast/{hospital}")
def get_forecast_for_hospital(hospital: str):
    data = _load_predictions()
    needle = hospital.strip().lower()
    for h in data.get("hospitals", []):
        if h["hospital"].lower() == needle:
            return {
                "generated_at_utc": data.get("generated_at_utc"),
                "source_update_time": data.get("source_update_time"),
                "target": data.get("target"),
                **h,
            }
    raise HTTPException(status_code=404, detail=f"Hospital not found: {hospital}")