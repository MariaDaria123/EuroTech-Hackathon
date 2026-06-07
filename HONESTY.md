# HONESTY.md

> Mandatory disclosure for the hackathon. This file lives at the root of the repository. Judges cross-check it against code and the technical video.
>
> **The deal:** disclosed shortcuts are **not** penalized — that is the entire point of this file. Hidden ones are. Undisclosed pre-built code is heavily penalized, each undisclosed mock carries a small penalty, and a faked demo is heavily penalized. Telling the truth here costs you nothing.

---

## 1. Team — who did what

| Member | GitHub handle | Main contributions |
|---|---|---|
| Norbert Cesar | @Cesino | Backend architecture, ML training pipeline, GRU/BT models, data pipeline, FastAPI server |
| Matteo Medini | @matteomedini | Frontend dashboard, map visualisation, React components, routing simulation stub, UI improvements |
| Tudor | *(handle)* | Frontend UI improvements and fixes (collaborated with Matteo) |
| Maria | *(handle)* | Base frontend design in Figma, full pitch deck and business case, go-to-market strategy |

---

## 2. What is fully working

- **Historical A&E data replay.** The backend loads ~400k real HK Hospital Authority wait-time snapshots (18 hospitals, Oct 2025 – Jun 2026, 15-min cadence) and replays them one step at a time. Current wait times shown on the dashboard are real historical values.
- **GRU pressure forecasting.** A trained GRU sequence model (delta regressor) predicts `t3p95_minutes` (95th-pct wait for semi-urgent triage cat-3) at +1h and +3h per hospital. Model was trained on the real historical CSV. Validated against a naive persistence baseline (residual std ~9.6 min at 1h).
- **Model comparison.** At inference time the backend runs both GRU and histogram gradient boosting, picks the lower-validation-error model per hospital per horizon (GRU wins for all hospitals in current data).
- **Staggered inference.** +1h forecast reruns every 2 replay steps; +3h every 4 steps. Between runs the previous forecast is served from cache.
- **Pressure state classification.** `low` < 30 min, `moderate` 30–60, `high` 60–120, `critical` > 120. Applied to both current values and forecasts.
- **Interactive map.** Leaflet map with per-hospital circle markers, pressure heatmap (IDW interpolation), aura glow effects scaled to pressure state, hospital detail cards with current + forecast values.
- **Live-updating frontend.** Frontend polls `/forecast` every 30s, detects `generated_at_utc` change, flashes a "new prediction" indicator.
- **Warmup skip.** Backend automatically skips the first 24 steps on startup so the GRU always has a full lookback window before serving forecasts.

---

## 3. What is mocked, stubbed, or hardcoded

| What is faked | Where | Why we mocked it | What the real version would do |
|---|---|---|---|
| Ambulance locations & status | `frontend/app/figma/data/hkData.ts` | No real-time ambulance GPS feed available | Pull from Fire Services Department dispatch API |
| Emergency incident calls | `frontend/app/figma/data/hkData.ts` | No live 999-call feed available | Pull from live emergency dispatch feed |
| Patient severity & vitals | `frontend/app/figma/data/hkData.ts` | Not available without clinical integration | Triage data from paramedic handheld devices |
| Layer 2 routing simulation rendering | `HKMapPanel.tsx` (commented out) | Data is ready in `hkData.ts` but rendering was cut for time | Wire ambulance + incident markers, run cost-function routing, show A→B→C assignments |
| Hospital occupancy / bed count | Not shown in dashboard | Not in HA open data feed | Real occupancy from hospital HIS integration |
| Confidence intervals during warmup (first ~25 steps) | `backend/app/main.py` `_build_payload()` | GRU not yet warmed up; CI shown as ±0 (exact look-ahead used as placeholder) | GRU empirical CI from validation residuals (used after warmup) |

> **Note on the routing algorithm:** the cost-function heuristic in `hkData.ts` is real logic — `cost = w1·ambulance_to_patient + w2·patient_to_hospital + w3·predicted_pressure + w4·offload_proxy + w5·severity_penalty`. Given real ambulance and incident feeds it would produce genuine allocations. It is mocked only because those input feeds don't exist, not because the algorithm is fake.

---

## 4. External APIs, services & data sources

| Service / API / dataset | Used for | Real call or mocked? | Auth |
|---|---|---|---|
| HK Hospital Authority A&E feed (`ha.org.hk/opendata/aed/aedwtdata2-en.json`) | Training data collection, and the target of our forecasting | **Real** — data collected and committed to repo; demo runs from the committed CSV (no live call needed) | None (public) |
| DATA.GOV.HK historical archive | Full 8-month historical A&E snapshots | **Real** — data downloaded, committed to `data/raw/ae_history_detailed.csv` | None (public) |
| CartoDB dark tile layer | Map background tiles | **Real** — live tile requests in browser | None (public) |
| Esri World Imagery | Satellite tile layer (toggled via MAP/SATELLITE button) | **Real** — live tile requests in browser | None (public) |

---

## 5. Pre-existing code

| Item | Source | Roughly how much | License |
|---|---|---|---|
| FastAPI + Next.js project scaffold | Created by us before the hackathon (Jun 3 2026, commit `597f2c3`). Included: `backend/app/main.py` (stub, 31 lines), `requirements.txt` (5 packages), Next.js default page and layout. No business logic, no data, no models. | ~200 lines of boilerplate | Our own work |
| `CLAUDE.md` project spec | Written by us at project setup (Jun 3 2026) as an architectural brief | ~1 file | Our own work |

**Everything else in this repository — all scripts, all models, all training pipelines, the entire frontend dashboard, the backend CSV replay and ML inference system — was written during the hackathon window.**

The day before the hackathon we looked at the HA open data feed and DATA.GOV.HK to understand what data was available. We did not write any code or create any models before kickoff.

---

## 6. Known limitations & next steps

**Limitations we know about:**

- **No live feed in demo.** The demo runs from a committed historical CSV. The `predict_live.py` script (in `scripts/`) supports a real live feed but was not wired into the demo backend to avoid internet dependency during the presentation.
- **Critical state is rare in training data.** Fewer than 0.1% of rows in the training window exceed 120 min wait. The model has very few critical examples; pressure-state accuracy is highest for low/moderate/high.
- **Single validation window.** Models are validated on a single multi-month window, not a seasonally cross-validated production setup.
- **Empirical CI, not calibrated.** Confidence intervals are ±1.28 × validation residual std, not true probabilistic bounds.
- **No feedback loop.** Forecasts inform routing suggestions, but routing decisions do not update the pressure forecast.

**What we would build next:**

- **Live feed integration.** Swap historical CSV replay for real-time HA API polling; the inference pipeline already supports it via `scripts/predict_live.py`.
- **Feedback loop.** Predicted ED pressure → routing decision → actual patient distribution → updated pressure forecast. This is the key improvement: the routing layer should feed back into the forecasting layer so the system learns from its own decisions.
- **Direction model.** Trained GRU direction classifier (`gru_dir_v1`) is already in the repo and gives rise/fall/stable probabilities per horizon. Not yet wired into the frontend.
- **Real ambulance data.** With Fire Services Department GPS and dispatch data, the Layer 2 routing simulation becomes a real system rather than a demo.
- **More data depth.** Hospital-level occupancy, staffing, and offload delay data would allow forecasting true capacity rather than a wait-time proxy.
