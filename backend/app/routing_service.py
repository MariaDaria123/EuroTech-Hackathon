from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from routing_data import hospital_coordinate_rows
from routing_heuristic import (
    assign_patients,
    build_backend_coordinate_bundle,
    load_hospital_pressure_records,
    summary,
)
from simulation_generator import build_scenario

BACKEND_ROUTING_DIR = Path(__file__).resolve().parent / "data" / "routing"
PROCESSED_ROUTING_DIR = REPO_ROOT / "data" / "processed" / "routing_simulation"
PREDICTIONS_FILE = REPO_ROOT / "data" / "processed" / "predictions" / "latest.json"


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def run_routing_simulation(
    *,
    ambulances: int = 20,
    patients: int = 10,
    seed: int | None = None,
    speed_kmh: float = 35.0,
    max_severity_5_hospital_travel_minutes: float = 20.0,
) -> dict[str, Any]:
    hk_now = datetime.now(ZoneInfo("Asia/Hong_Kong")).replace(second=0, microsecond=0)
    generated_at_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
    run_seed = seed if seed is not None else int(datetime.now(timezone.utc).timestamp() * 1000) % 1_000_000_000

    scenario = build_scenario(
        ambulances=ambulances,
        patients=patients,
        seed=run_seed,
        start_time=hk_now.isoformat(),
    )
    scenario["generated_at_utc"] = generated_at_utc

    hospitals, pressure_metadata = load_hospital_pressure_records(str(PREDICTIONS_FILE))
    assignments, unassigned = assign_patients(
        scenario,
        hospitals,
        speed_kmh=speed_kmh,
        max_severity_5_hospital_minutes=max_severity_5_hospital_travel_minutes,
    )
    summary_data = summary(
        assignments,
        unassigned,
        total_ambulances=len(scenario.get("ambulances", [])),
        total_patients=len(scenario.get("patients", [])),
    )

    assignments_payload = {
        "simulation": True,
        "generated_at_utc": generated_at_utc,
        "seed": run_seed,
        "scenario_path": str(PROCESSED_ROUTING_DIR / "simulated_scenario.json"),
        "hospital_pressure": pressure_metadata,
        "assignments": assignments,
        "unassigned_patients": unassigned,
        "summary": summary_data,
    }
    coordinate_bundle = build_backend_coordinate_bundle(
        scenario=scenario,
        assignments=assignments,
        unassigned=unassigned,
        hospitals=hospitals,
        pressure_metadata=pressure_metadata,
        summary_data=summary_data,
    )
    coordinate_bundle["generated_at_utc"] = generated_at_utc
    coordinate_bundle["seed"] = run_seed
    coordinate_bundle["speed_kmh"] = speed_kmh
    coordinate_bundle["max_severity_5_hospital_travel_minutes"] = max_severity_5_hospital_travel_minutes

    hospital_payload = {
        "simulation": False,
        "source": "real_hospital_locations",
        "hospitals": hospital_coordinate_rows(),
    }

    _write_json(PROCESSED_ROUTING_DIR / "simulated_scenario.json", scenario)
    _write_json(PROCESSED_ROUTING_DIR / "routing_assignments.json", assignments_payload)
    _write_json(BACKEND_ROUTING_DIR / "latest_scenario.json", scenario)
    _write_json(BACKEND_ROUTING_DIR / "hospital_coordinates.json", hospital_payload)
    _write_json(BACKEND_ROUTING_DIR / "latest_assignments.json", assignments_payload)
    _write_json(BACKEND_ROUTING_DIR / "latest_coordinates_bundle.json", coordinate_bundle)

    return coordinate_bundle
