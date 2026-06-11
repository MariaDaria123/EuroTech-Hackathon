#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

from routing_data import FALLBACK_HOSPITAL_PRESSURE, HOSPITAL_LOCATIONS, hospital_coordinate_rows

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
BACKEND_ROUTING_DIR = REPO_ROOT / "backend" / "app" / "data" / "routing"

DEFAULT_PRESSURE_FILE = "data/processed/predictions/latest.json"
DEFAULT_OUTPUT_FILE = "data/processed/routing_simulation/routing_assignments.json"

STATE_SCORES = {
    "low": 20.0,
    "moderate": 50.0,
    "high": 75.0,
    "critical": 95.0,
}

PRESSURE_COST_SCALE = 10.0

SEVERITY_WEIGHTS = {
    5: {
        "ambulance_weight": 0.45,
        "hospital_travel_weight": 0.40,
        "current_pressure_weight": 0.10,
        "predicted_pressure_weight": 0.05,
    },
    4: {
        "ambulance_weight": 0.40,
        "hospital_travel_weight": 0.35,
        "current_pressure_weight": 0.15,
        "predicted_pressure_weight": 0.10,
    },
    3: {
        "ambulance_weight": 0.30,
        "hospital_travel_weight": 0.30,
        "current_pressure_weight": 0.20,
        "predicted_pressure_weight": 0.20,
    },
    2: {
        "ambulance_weight": 0.20,
        "hospital_travel_weight": 0.25,
        "current_pressure_weight": 0.25,
        "predicted_pressure_weight": 0.30,
    },
    1: {
        "ambulance_weight": 0.15,
        "hospital_travel_weight": 0.20,
        "current_pressure_weight": 0.30,
        "predicted_pressure_weight": 0.35,
    },
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Heuristic ambulance-to-hospital routing simulation for FlowGuard.")
    parser.add_argument("--scenario", required=True, help="Path to a simulated scenario JSON.")
    parser.add_argument(
        "--hospital-pressure",
        default=DEFAULT_PRESSURE_FILE,
        help="Path to FlowGuard hospital-pressure output. Falls back to simulated pressure if missing.",
    )
    parser.add_argument("--speed-kmh", type=float, default=35.0, help="Average travel speed for straight-line ETA estimates.")
    parser.add_argument(
        "--max-severity-5-hospital-travel-minutes",
        type=float,
        default=20.0,
        help="Hard limit for severity-5 patient-to-hospital travel unless every hospital exceeds it.",
    )
    parser.add_argument("--out", default=DEFAULT_OUTPUT_FILE, help="Where to write assignment JSON.")
    return parser.parse_args()


def safe_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def state_from_minutes(minutes: float) -> str:
    if minutes <= 30:
        return "low"
    if minutes <= 60:
        return "moderate"
    if minutes <= 120:
        return "high"
    return "critical"


def score_from_minutes(minutes: float | None) -> float | None:
    if minutes is None:
        return None
    return round(max(0.0, min(100.0, float(minutes))), 1)


def merged_hospital_record(hospital: str, partial: dict[str, Any] | None = None) -> dict[str, Any]:
    partial = partial or {}
    coords = HOSPITAL_LOCATIONS[hospital]
    fallback = FALLBACK_HOSPITAL_PRESSURE[hospital]

    current_minutes = safe_float(partial.get("current_pressure_minutes"))
    predicted_1h_minutes = safe_float(partial.get("predicted_pressure_minutes_1h"))
    predicted_3h_minutes = safe_float(partial.get("predicted_pressure_minutes_3h"))

    current_state = partial.get("current_pressure_state")
    if not current_state and current_minutes is not None:
        current_state = state_from_minutes(current_minutes)
    current_state = current_state or fallback["current_pressure_state"]

    predicted_state_1h = partial.get("predicted_pressure_state_1h")
    if not predicted_state_1h and predicted_1h_minutes is not None:
        predicted_state_1h = state_from_minutes(predicted_1h_minutes)
    predicted_state_1h = predicted_state_1h or fallback["predicted_pressure_state_1h"]

    predicted_state_3h = partial.get("predicted_pressure_state_3h")
    if not predicted_state_3h and predicted_3h_minutes is not None:
        predicted_state_3h = state_from_minutes(predicted_3h_minutes)
    predicted_state_3h = predicted_state_3h or fallback["predicted_pressure_state_3h"]

    current_score = safe_float(partial.get("current_pressure_score"))
    if current_score is None:
        current_score = score_from_minutes(current_minutes)
    if current_score is None:
        current_score = fallback["current_pressure_score"]

    predicted_score_1h = safe_float(partial.get("predicted_pressure_score_1h"))
    if predicted_score_1h is None:
        predicted_score_1h = score_from_minutes(predicted_1h_minutes)
    if predicted_score_1h is None:
        predicted_score_1h = fallback["predicted_pressure_score_1h"]

    predicted_score_3h = safe_float(partial.get("predicted_pressure_score_3h"))
    if predicted_score_3h is None:
        predicted_score_3h = score_from_minutes(predicted_3h_minutes)
    if predicted_score_3h is None:
        predicted_score_3h = fallback["predicted_pressure_score_3h"]

    return {
        "hospital": hospital,
        "lat": coords["lat"],
        "lng": coords["lng"],
        "district": coords["district"],
        "current_pressure_state": current_state,
        "predicted_pressure_state_1h": predicted_state_1h,
        "predicted_pressure_state_3h": predicted_state_3h,
        "current_pressure_score": round(current_score, 1),
        "predicted_pressure_score_1h": round(predicted_score_1h, 1),
        "predicted_pressure_score_3h": round(predicted_score_3h, 1),
        "current_pressure_minutes": current_minutes,
        "predicted_pressure_minutes_1h": predicted_1h_minutes,
        "predicted_pressure_minutes_3h": predicted_3h_minutes,
    }


def adapt_live_prediction_payload(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    adapted: dict[str, dict[str, Any]] = {}
    for record in payload.get("hospitals", []):
        hospital = record.get("hospital")
        if hospital not in HOSPITAL_LOCATIONS:
            continue
        current = record.get("current", {})
        forecasts = record.get("forecasts", {})
        f1 = forecasts.get("1h", {})
        f3 = forecasts.get("3h", {})
        adapted[hospital] = {
            "current_pressure_minutes": safe_float(current.get("minutes")),
            "current_pressure_state": current.get("state"),
            "predicted_pressure_minutes_1h": safe_float(f1.get("predicted_minutes")),
            "predicted_pressure_state_1h": f1.get("predicted_state"),
            "predicted_pressure_minutes_3h": safe_float(f3.get("predicted_minutes")),
            "predicted_pressure_state_3h": f3.get("predicted_state"),
        }
    return adapted


def adapt_flat_prediction_records(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    adapted: dict[str, dict[str, Any]] = {}
    for record in records:
        hospital = record.get("hospital")
        if hospital not in HOSPITAL_LOCATIONS:
            continue
        target = adapted.setdefault(hospital, {})
        target["current_pressure_minutes"] = safe_float(record.get("current_value_minutes"))
        target["current_pressure_state"] = record.get("current_pressure_state")

        horizon = str(record.get("prediction_horizon", "")).strip("+")
        if horizon == "1h":
            target["predicted_pressure_minutes_1h"] = safe_float(record.get("predicted_value_minutes"))
            target["predicted_pressure_state_1h"] = record.get("predicted_pressure_state")
        elif horizon == "3h":
            target["predicted_pressure_minutes_3h"] = safe_float(record.get("predicted_value_minutes"))
            target["predicted_pressure_state_3h"] = record.get("predicted_pressure_state")
    return adapted


def load_hospital_pressure_records(path_str: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    path = Path(path_str)
    partials: dict[str, dict[str, Any]] = {}
    metadata: dict[str, Any] = {
        "pressure_source": str(path),
        "pressure_source_exists": path.exists(),
        "pressure_source_mode": "fallback_simulated",
        "pressure_source_simulation": True,
    }

    if path.exists():
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, dict) and isinstance(payload.get("hospitals"), list):
            partials = adapt_live_prediction_payload(payload)
            metadata.update(
                {
                    "pressure_source_mode": "flowguard_latest_json",
                    "pressure_source_simulation": False,
                    "pressure_generated_at_utc": payload.get("generated_at_utc"),
                    "pressure_source_update_time": payload.get("source_update_time"),
                }
            )
        elif isinstance(payload, list):
            partials = adapt_flat_prediction_records(payload)
            metadata.update(
                {
                    "pressure_source_mode": "flowguard_flat_records",
                    "pressure_source_simulation": False,
                }
            )

    hospitals = [
        merged_hospital_record(name, partials.get(name))
        for name in sorted(HOSPITAL_LOCATIONS)
    ]
    return hospitals, metadata


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius_km = 6371.0
    lat1_rad = math.radians(lat1)
    lat2_rad = math.radians(lat2)
    delta_lat = math.radians(lat2 - lat1)
    delta_lng = math.radians(lng2 - lng1)

    a = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(delta_lng / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return radius_km * c


def travel_minutes(lat1: float, lng1: float, lat2: float, lng2: float, speed_kmh: float) -> float:
    if speed_kmh <= 0:
        raise ValueError("speed_kmh must be positive")
    distance_km = haversine_km(lat1, lng1, lat2, lng2)
    return (distance_km / speed_kmh) * 60.0


def overflow_penalty(severity: int, current_score: float, predicted_score_1h: float) -> float:
    peak_pressure = max(current_score, predicted_score_1h)
    if peak_pressure >= 90:
        return {1: 22.0, 2: 18.0, 3: 10.0, 4: 4.0, 5: 0.0}[severity]
    if peak_pressure >= 80:
        return {1: 12.0, 2: 10.0, 3: 6.0, 4: 2.5, 5: 0.0}[severity]
    if peak_pressure >= 70:
        return {1: 6.0, 2: 5.0, 3: 2.5, 4: 1.0, 5: 0.0}[severity]
    return 0.0


def severity_five_hospital_allowed(
    patient: dict[str, Any],
    hospital: dict[str, Any],
    hospitals: list[dict[str, Any]],
    speed_kmh: float,
    max_hospital_minutes: float,
) -> bool:
    patient_to_hospital = travel_minutes(
        patient["lat"],
        patient["lng"],
        hospital["lat"],
        hospital["lng"],
        speed_kmh,
    )
    within_limit_exists = any(
        travel_minutes(patient["lat"], patient["lng"], candidate["lat"], candidate["lng"], speed_kmh)
        <= max_hospital_minutes
        for candidate in hospitals
    )
    if within_limit_exists and patient_to_hospital > max_hospital_minutes:
        return False
    return True


def assignment_reason(
    patient: dict[str, Any],
    chosen_hospital: dict[str, Any],
    candidate: dict[str, Any],
    hospitals: list[dict[str, Any]],
    max_severity_5_hospital_minutes: float,
    speed_kmh: float,
) -> str:
    severity = int(patient["severity"])
    peak_state = chosen_hospital["predicted_pressure_state_1h"]
    if severity == 5:
        if peak_state in {"high", "critical"}:
            return "severity 5 prioritized fastest time-to-care despite elevated ED pressure"
        return (
            "severity 5 prioritized fastest safe time-to-care within the "
            f"{max_severity_5_hospital_minutes:.0f}-minute hospital travel limit"
        )

    nearest_hospital = min(
        hospitals,
        key=lambda hospital: travel_minutes(
            patient["lat"],
            patient["lng"],
            hospital["lat"],
            hospital["lng"],
            speed_kmh,
        ),
    )
    if severity in {1, 2} and nearest_hospital["hospital"] != chosen_hospital["hospital"]:
        if chosen_hospital["predicted_pressure_score_1h"] < nearest_hospital["predicted_pressure_score_1h"]:
            return "lower severity allowed avoiding a more overloaded nearby hospital"

    if severity == 4:
        return "severity 4 prioritized travel time strongly while still penalizing ED pressure"
    if severity == 3:
        return "severity 3 balanced response time with current and predicted ED pressure"
    return "lower severity balanced travel time against overflow avoidance"


def candidate_cost(
    patient: dict[str, Any],
    ambulance: dict[str, Any],
    hospital: dict[str, Any],
    hospitals: list[dict[str, Any]],
    speed_kmh: float,
    max_severity_5_hospital_minutes: float,
) -> dict[str, Any] | None:
    severity = int(patient["severity"])
    if severity == 5 and not severity_five_hospital_allowed(
        patient,
        hospital,
        hospitals,
        speed_kmh,
        max_severity_5_hospital_minutes,
    ):
        return None

    ambulance_to_patient = travel_minutes(
        ambulance["lat"],
        ambulance["lng"],
        patient["lat"],
        patient["lng"],
        speed_kmh,
    )
    patient_to_hospital = travel_minutes(
        patient["lat"],
        patient["lng"],
        hospital["lat"],
        hospital["lng"],
        speed_kmh,
    )

    weights = SEVERITY_WEIGHTS[severity]
    scaled_current_pressure = hospital["current_pressure_score"] / PRESSURE_COST_SCALE
    scaled_predicted_pressure = hospital["predicted_pressure_score_1h"] / PRESSURE_COST_SCALE
    overflow = overflow_penalty(
        severity,
        hospital["current_pressure_score"],
        hospital["predicted_pressure_score_1h"],
    )
    total_cost = (
        ambulance_to_patient * weights["ambulance_weight"]
        + patient_to_hospital * weights["hospital_travel_weight"]
        + scaled_current_pressure * weights["current_pressure_weight"]
        + scaled_predicted_pressure * weights["predicted_pressure_weight"]
        + overflow
    )

    return {
        "patient_id": patient["patient_id"],
        "severity": severity,
        "complaint": patient["complaint"],
        "call_time": patient["call_time"],
        "ambulance_id": ambulance["ambulance_id"],
        "hospital": hospital["hospital"],
        "ambulance_to_patient_minutes": round(ambulance_to_patient, 2),
        "patient_to_hospital_minutes": round(patient_to_hospital, 2),
        "current_pressure_state": hospital["current_pressure_state"],
        "predicted_pressure_state_1h": hospital["predicted_pressure_state_1h"],
        "predicted_pressure_state_3h": hospital["predicted_pressure_state_3h"],
        "current_pressure_score": hospital["current_pressure_score"],
        "predicted_pressure_score_1h": hospital["predicted_pressure_score_1h"],
        "predicted_pressure_score_3h": hospital["predicted_pressure_score_3h"],
        "total_cost": round(total_cost, 2),
        "reason": "",
    }


def assign_patients(
    scenario: dict[str, Any],
    hospitals: list[dict[str, Any]],
    speed_kmh: float,
    max_severity_5_hospital_minutes: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    available_ambulances = [dict(ambulance) for ambulance in scenario.get("ambulances", []) if not ambulance.get("occupied", False)]
    patients = sorted(
        [dict(patient) for patient in scenario.get("patients", [])],
        key=lambda patient: (-int(patient["severity"]), patient["call_time"], patient["patient_id"]),
    )

    assignments: list[dict[str, Any]] = []
    unassigned: list[dict[str, Any]] = []

    for patient in patients:
        best_candidate: dict[str, Any] | None = None
        best_ambulance_index: int | None = None

        for ambulance_index, ambulance in enumerate(available_ambulances):
            for hospital in hospitals:
                candidate = candidate_cost(
                    patient,
                    ambulance,
                    hospital,
                    hospitals,
                    speed_kmh,
                    max_severity_5_hospital_minutes,
                )
                if candidate is None:
                    continue
                if best_candidate is None or candidate["total_cost"] < best_candidate["total_cost"]:
                    best_candidate = candidate
                    best_ambulance_index = ambulance_index

        if best_candidate is None or best_ambulance_index is None:
            unassigned.append(
                {
                    "patient_id": patient["patient_id"],
                    "severity": patient["severity"],
                    "complaint": patient["complaint"],
                    "reason": "No valid ambulance and hospital combination available.",
                }
            )
            continue

        chosen_hospital = next(
            hospital for hospital in hospitals if hospital["hospital"] == best_candidate["hospital"]
        )
        best_candidate["reason"] = assignment_reason(
            patient,
            chosen_hospital,
            best_candidate,
            hospitals,
            max_severity_5_hospital_minutes,
            speed_kmh,
        )
        assignments.append(best_candidate)
        del available_ambulances[best_ambulance_index]

    return assignments, unassigned


def summary(assignments: list[dict[str, Any]], unassigned: list[dict[str, Any]], total_ambulances: int, total_patients: int) -> dict[str, Any]:
    if assignments:
        avg_ambulance_to_patient = round(
            sum(item["ambulance_to_patient_minutes"] for item in assignments) / len(assignments),
            2,
        )
        avg_patient_to_hospital = round(
            sum(item["patient_to_hospital_minutes"] for item in assignments) / len(assignments),
            2,
        )
        avg_pressure_score = round(
            sum(item["current_pressure_score"] for item in assignments) / len(assignments),
            2,
        )
    else:
        avg_ambulance_to_patient = None
        avg_patient_to_hospital = None
        avg_pressure_score = None

    return {
        "patients": total_patients,
        "ambulances": total_ambulances,
        "assigned": len(assignments),
        "unassigned": len(unassigned),
        "average_ambulance_to_patient_minutes": avg_ambulance_to_patient,
        "average_patient_to_hospital_minutes": avg_patient_to_hospital,
        "average_pressure_score": avg_pressure_score,
    }


def print_report(
    assignments: list[dict[str, Any]],
    unassigned: list[dict[str, Any]],
    hospitals: list[dict[str, Any]],
    scenario: dict[str, Any],
    pressure_metadata: dict[str, Any],
    summary_data: dict[str, Any],
) -> None:
    print("FlowGuard Routing Simulation")
    print()
    print(f"Patients: {len(scenario.get('patients', []))}")
    print(f"Ambulances available: {len([a for a in scenario.get('ambulances', []) if not a.get('occupied', False)])}")
    print(f"Hospitals considered: {len(hospitals)}")
    source_label = pressure_metadata["pressure_source_mode"]
    source_note = "simulated fallback" if pressure_metadata["pressure_source_simulation"] else "FlowGuard forecast output"
    print(f"Hospital pressure source: {source_label} ({source_note})")
    print()
    print("Assignments:")

    if not assignments:
        print("No assignments produced.")
    for assignment in assignments:
        print(f"{assignment['patient_id']} | severity {assignment['severity']} | {assignment['complaint']}")
        print(f"  Ambulance: {assignment['ambulance_id']}")
        print(f"  Hospital: {assignment['hospital']}")
        print(f"  ambulance_to_patient: {assignment['ambulance_to_patient_minutes']:.2f} min")
        print(f"  patient_to_hospital: {assignment['patient_to_hospital_minutes']:.2f} min")
        print(f"  hospital_current_pressure: {assignment['current_pressure_state']}")
        print(f"  hospital_predicted_1h: {assignment['predicted_pressure_state_1h']}")
        print(f"  total_cost: {assignment['total_cost']:.2f}")
        print(f"  reason: {assignment['reason']}")
        print()

    if unassigned:
        print("Unassigned:")
        for item in unassigned:
            print(f"{item['patient_id']} | severity {item['severity']} | {item['reason']}")
        print()

    print("Summary:")
    print(f"Assigned patients: {summary_data['assigned']}")
    print(f"Unassigned patients: {summary_data['unassigned']}")
    print(f"Average ambulance-to-patient time: {summary_data['average_ambulance_to_patient_minutes']} min")
    print(f"Average patient-to-hospital time: {summary_data['average_patient_to_hospital_minutes']} min")
    print(f"Average hospital pressure score: {summary_data['average_pressure_score']}")


def build_backend_coordinate_bundle(
    scenario: dict[str, Any],
    assignments: list[dict[str, Any]],
    unassigned: list[dict[str, Any]],
    hospitals: list[dict[str, Any]],
    pressure_metadata: dict[str, Any],
    summary_data: dict[str, Any],
) -> dict[str, Any]:
    return {
        "simulation": True,
        "bounding_box": scenario.get("bounding_box"),
        "scenario_start_time": scenario.get("scenario_start_time"),
        "hospital_pressure": pressure_metadata,
        "hospitals": hospital_coordinate_rows(),
        "ambulances": scenario.get("ambulances", []),
        "patients": scenario.get("patients", []),
        "assignments": assignments,
        "unassigned_patients": unassigned,
        "summary": summary_data,
    }


def main() -> int:
    args = parse_args()
    scenario_path = Path(args.scenario)
    scenario = json.loads(scenario_path.read_text(encoding="utf-8"))
    hospitals, pressure_metadata = load_hospital_pressure_records(args.hospital_pressure)
    assignments, unassigned = assign_patients(
        scenario,
        hospitals,
        speed_kmh=args.speed_kmh,
        max_severity_5_hospital_minutes=args.max_severity_5_hospital_travel_minutes,
    )
    summary_data = summary(
        assignments,
        unassigned,
        total_ambulances=len(scenario.get("ambulances", [])),
        total_patients=len(scenario.get("patients", [])),
    )

    payload = {
        "simulation": True,
        "scenario_path": str(scenario_path),
        "hospital_pressure": pressure_metadata,
        "assignments": assignments,
        "unassigned_patients": unassigned,
        "summary": summary_data,
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    BACKEND_ROUTING_DIR.mkdir(parents=True, exist_ok=True)
    backend_hospitals_path = BACKEND_ROUTING_DIR / "hospital_coordinates.json"
    backend_hospitals_path.write_text(
        json.dumps(
            {
                "simulation": False,
                "source": "real_hospital_locations",
                "hospitals": hospital_coordinate_rows(),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    backend_assignments_path = BACKEND_ROUTING_DIR / "latest_assignments.json"
    backend_assignments_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    backend_bundle_path = BACKEND_ROUTING_DIR / "latest_coordinates_bundle.json"
    backend_bundle_path.write_text(
        json.dumps(
            build_backend_coordinate_bundle(
                scenario=scenario,
                assignments=assignments,
                unassigned=unassigned,
                hospitals=hospitals,
                pressure_metadata=pressure_metadata,
                summary_data=summary_data,
            ),
            indent=2,
        ),
        encoding="utf-8",
    )

    print_report(assignments, unassigned, hospitals, scenario, pressure_metadata, summary_data)
    print()
    print(f"Output: {out_path}")
    print(f"Backend hospital coordinates: {backend_hospitals_path}")
    print(f"Backend routing assignments: {backend_assignments_path}")
    print(f"Backend coordinate bundle: {backend_bundle_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
