# CLAUDE.md

## Project

We are building **FlowGuard**, a HealthTech AI hackathon project for the EuroTech × HKTE Hackathon.

FlowGuard forecasts emergency department pressure across Hong Kong hospitals using real public A&E waiting-time data, then demonstrates how forecast-aware emergency routing could reduce overload risk compared with naive nearest-hospital routing.

The project must be honest: the forecasting layer uses real data where possible; the ambulance-routing layer is a simulation.

---

## One-sentence description

FlowGuard predicts future A&E pressure states across Hong Kong hospitals and uses those predictions in a simulated emergency-routing system to support safer ambulance-to-hospital decisions.

---

## Core thesis

Hong Kong already publishes live A&E waiting-time data. The gap is not visibility alone; the gap is using those signals to forecast where pressure will worsen and to support better operational decisions before emergency departments become overloaded.

FlowGuard does two things:

1. Forecasts ED/A&E pressure states from historical and live waiting-time data.
2. Simulates emergency calls and ambulance locations to show how pressure-aware routing can outperform nearest-hospital routing.

---

## Hackathon judging alignment

The project should optimize for:

- Innovation
- Impact and scalability
- Feasibility
- Hong Kong ecosystem alignment
- Presentation clarity

One working feature matters more than five mocked features.

The most important deliverable is a clean, defensible demo:

1. Show current Hong Kong A&E pressure.
2. Predict +15m / +1h / +3h pressure.
3. Simulate emergency calls and ambulances.
4. Compare nearest-hospital routing vs FlowGuard routing.
5. Explain what is real, what is simulated, and why.

---

## What is real vs simulated

Create and maintain `HONESTY.md` at the repo root.

### Real

- Hong Kong A&E waiting-time data.
- Hospital names and locations.
- Historical waiting-time snapshots.
- Forecasting pipeline trained on historical A&E data.
- Live inference from the real-time A&E JSON API after normalization.
- Frontend dashboard and visualizations.
- Routing algorithm logic.

### Simulated

- Ambulance locations.
- Emergency calls.
- Patient severity.
- Ambulance availability.
- Hospital occupancy.
- Staff availability.
- Ambulance offload delay.
- Bed availability.
- Discharge bottlenecks.

### Not claimed

- We do not dispatch real ambulances.
- We do not use live ambulance GPS.
- We do not use live emergency-call feeds.
- We do not predict true hospital occupancy unless real occupancy data exists.
- We do not make clinical triage decisions.
- We do not optimize or claim to reduce mortality directly.
- We do not replace emergency dispatchers, clinicians, or hospital command centers.

Use the phrase **ED pressure state**, not **hospital occupancy**, unless true occupancy data is available.

---

## Product structure

FlowGuard has two layers.

### Layer 1: ED pressure forecasting

This is the real core product.

Input:

- Historical A&E wait-time snapshots.
- Live A&E wait-time JSON from the Hong Kong Hospital Authority source.
- Timestamp features.
- Hospital identity.
- Recent wait-time lags.
- Rolling means and slopes.
- Same-cluster or nearby-hospital pressure if available.
- Optional: weather, traffic, holidays, events.

Output:

- Predicted ED pressure state per hospital.
- Forecast horizon: +15m, +1h, +3h if feasible.
- Confidence.
- Top drivers.
- Error metrics against baseline.

Main target:

- `t3p95_minutes` for urgent-case pressure.
- Optionally `t45p95_minutes` for broader ED crowding pressure.

For +15m prediction, prioritize:

- current wait value
- lag 15m
- lag 30m
- lag 60m
- rolling mean
- rolling max
- rolling slope
- hospital ID
- hour of day
- day of week
- same-hospital same-hour baseline
- same-cluster current average
- nearest-hospital current average

Do not over-prioritize weather/events/traffic for +15m forecasting. They are secondary.

### Layer 2: Routing simulation

This is a demo/decision-support module, not a real dispatch system.

Input:

- Forecasted ED pressure states from Layer 1.
- Simulated patient calls.
- Simulated patient severity.
- Simulated ambulance locations.
- Hospital locations.
- Optional simulated offload risk.

Output:

- Recommended ambulance-to-patient-to-hospital assignment.
- Comparison against nearest-hospital baseline.
- Metrics:
  - average time-to-care
  - number of patients routed to critical hospitals
  - average offload-risk score
  - system pressure after routing
  - ambulance availability after scenario

The routing simulator should answer:

> Does using predicted ED pressure improve emergency routing decisions compared with simply sending every patient to the nearest suitable hospital?

---

## Recommended routing logic

Use a simple weighted cost function first.

```txt
cost(patient, ambulance, hospital) =
  w1 * ambulance_to_patient_time
+ w2 * patient_to_hospital_time
+ w3 * predicted_ed_pressure
+ w4 * offload_delay_proxy
+ w5 * severity_mismatch_penalty