from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="EuroTech Hackathon API")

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