#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import random
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from routing_data import HK_BOUNDING_BOX, HOSPITAL_LOCATIONS

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
BACKEND_ROUTING_DIR = REPO_ROOT / "backend" / "app" / "data" / "routing"

DEFAULT_START_TIME = "2026-06-06T08:00:00+08:00"

COMPLAINTS_BY_SEVERITY = {
    1: ["mild fever", "ankle injury"],
    2: ["ankle injury", "mild fever", "abdominal pain"],
    3: ["abdominal pain", "shortness of breath"],
    4: ["chest pain", "severe bleeding", "shortness of breath"],
    5: ["chest pain", "severe bleeding", "unconscious patient"],
}

SEVERITY_WEIGHTS = (
    (1, 0.12),
    (2, 0.24),
    (3, 0.32),
    (4, 0.22),
    (5, 0.10),
)

AMBULANCE_CLUSTER_HOSPITALS = (
    "Pok Oi Hospital",
    "Queen Mary Hospital",
    "United Christian Hospital",
)

AMBULANCE_CLUSTER_WEIGHTS = {
    "Pok Oi Hospital": 0.38,
    "Queen Mary Hospital": 0.31,
    "United Christian Hospital": 0.31,
}

AMBULANCE_CLUSTER_MIN_RADIUS = 0.0048
AMBULANCE_CLUSTER_MAX_RADIUS = 0.0125

PATIENT_LAND_ZONES = (
    {"label": "Yuen Long", "lat": 22.4440, "lng": 114.0240, "spread_lat": 0.0060, "spread_lng": 0.0070, "weight": 0.11},
    {"label": "Pok Fu Lam", "lat": 22.2730, "lng": 114.1360, "spread_lat": 0.0055, "spread_lng": 0.0060, "weight": 0.08},
    {"label": "Kwun Tong", "lat": 22.3160, "lng": 114.2280, "spread_lat": 0.0060, "spread_lng": 0.0065, "weight": 0.11},
    {"label": "Mong Kok", "lat": 22.3210, "lng": 114.1710, "spread_lat": 0.0055, "spread_lng": 0.0055, "weight": 0.10},
    {"label": "Yau Ma Tei", "lat": 22.3120, "lng": 114.1710, "spread_lat": 0.0050, "spread_lng": 0.0050, "weight": 0.08},
    {"label": "Sha Tin", "lat": 22.3830, "lng": 114.1890, "spread_lat": 0.0065, "spread_lng": 0.0065, "weight": 0.10},
    {"label": "Tsuen Wan", "lat": 22.3710, "lng": 114.1160, "spread_lat": 0.0060, "spread_lng": 0.0060, "weight": 0.09},
    {"label": "Tuen Mun", "lat": 22.3920, "lng": 113.9780, "spread_lat": 0.0065, "spread_lng": 0.0070, "weight": 0.09},
    {"label": "Tseung Kwan O", "lat": 22.3160, "lng": 114.2590, "spread_lat": 0.0060, "spread_lng": 0.0060, "weight": 0.09},
    {"label": "Tai Po", "lat": 22.4500, "lng": 114.1700, "spread_lat": 0.0060, "spread_lng": 0.0060, "weight": 0.06},
    {"label": "Sheung Shui", "lat": 22.4980, "lng": 114.1270, "spread_lat": 0.0055, "spread_lng": 0.0060, "weight": 0.05},
    {"label": "Chai Wan", "lat": 22.2660, "lng": 114.2420, "spread_lat": 0.0045, "spread_lng": 0.0050, "weight": 0.04},
)

PATIENT_ZONE_SAMPLES = 3


def _clamp(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, value))


def _clustered_point(
    center_lat: float,
    center_lng: float,
    *,
    spread_lat: float,
    spread_lng: float,
    rng: random.Random,
) -> tuple[float, float]:
    lat = _clamp(
        rng.gauss(center_lat, spread_lat),
        HK_BOUNDING_BOX["min_lat"],
        HK_BOUNDING_BOX["max_lat"],
    )
    lng = _clamp(
        rng.gauss(center_lng, spread_lng),
        HK_BOUNDING_BOX["min_lng"],
        HK_BOUNDING_BOX["max_lng"],
    )
    return round(lat, 5), round(lng, 5)


def _ring_point(
    center_lat: float,
    center_lng: float,
    *,
    min_radius: float,
    max_radius: float,
    rng: random.Random,
) -> tuple[float, float]:
    radius = rng.uniform(min_radius, max_radius)
    angle = rng.uniform(0.0, math.tau)
    lat = _clamp(
        center_lat + math.cos(angle) * radius,
        HK_BOUNDING_BOX["min_lat"],
        HK_BOUNDING_BOX["max_lat"],
    )
    lng = _clamp(
        center_lng + math.sin(angle) * radius,
        HK_BOUNDING_BOX["min_lng"],
        HK_BOUNDING_BOX["max_lng"],
    )
    return round(lat, 5), round(lng, 5)


def _point_distance(
    lat_a: float,
    lng_a: float,
    lat_b: float,
    lng_b: float,
) -> float:
    return math.hypot(lat_a - lat_b, lng_a - lng_b)


def random_point(rng: random.Random) -> tuple[float, float]:
    lat = rng.uniform(HK_BOUNDING_BOX["min_lat"], HK_BOUNDING_BOX["max_lat"])
    lng = rng.uniform(HK_BOUNDING_BOX["min_lng"], HK_BOUNDING_BOX["max_lng"])
    return round(lat, 5), round(lng, 5)


def choose_severity(rng: random.Random) -> int:
    levels = [level for level, _ in SEVERITY_WEIGHTS]
    weights = [weight for _, weight in SEVERITY_WEIGHTS]
    return int(rng.choices(levels, weights=weights, k=1)[0])


def _choose_ambulance_cluster(index: int, rng: random.Random) -> str:
    if index < len(AMBULANCE_CLUSTER_HOSPITALS):
        return AMBULANCE_CLUSTER_HOSPITALS[index]

    return str(
        rng.choices(
            AMBULANCE_CLUSTER_HOSPITALS,
            weights=[AMBULANCE_CLUSTER_WEIGHTS[name] for name in AMBULANCE_CLUSTER_HOSPITALS],
            k=1,
        )[0]
    )


def _choose_spread_patient_point(
    existing_patients: list[dict[str, Any]],
    used_zones: set[str],
    rng: random.Random,
) -> tuple[float, float, dict[str, Any]]:
    candidate_zones = [zone for zone in PATIENT_LAND_ZONES if zone["label"] not in used_zones]
    if not candidate_zones:
        candidate_zones = list(PATIENT_LAND_ZONES)

    rng.shuffle(candidate_zones)

    best_candidate: tuple[float, float, dict[str, Any]] | None = None
    best_score = -1.0

    for zone in candidate_zones:
        for _ in range(PATIENT_ZONE_SAMPLES):
            lat, lng = _clustered_point(
                zone["lat"],
                zone["lng"],
                spread_lat=zone["spread_lat"],
                spread_lng=zone["spread_lng"],
                rng=rng,
            )
            if not existing_patients:
                return lat, lng, zone

            min_distance = min(
                _point_distance(lat, lng, patient["lat"], patient["lng"])
                for patient in existing_patients
            )
            if min_distance > best_score:
                best_score = min_distance
                best_candidate = (lat, lng, zone)

    if best_candidate is None:
        fallback_zone = candidate_zones[0]
        lat, lng = _clustered_point(
            fallback_zone["lat"],
            fallback_zone["lng"],
            spread_lat=fallback_zone["spread_lat"],
            spread_lng=fallback_zone["spread_lng"],
            rng=rng,
        )
        return lat, lng, fallback_zone

    return best_candidate


def generate_ambulances(count: int, rng: random.Random) -> list[dict[str, Any]]:
    ambulances: list[dict[str, Any]] = []
    for index in range(1, count + 1):
        cluster_hospital = _choose_ambulance_cluster(index - 1, rng)
        cluster = HOSPITAL_LOCATIONS[cluster_hospital]
        lat, lng = _ring_point(
            cluster["lat"],
            cluster["lng"],
            min_radius=AMBULANCE_CLUSTER_MIN_RADIUS,
            max_radius=AMBULANCE_CLUSTER_MAX_RADIUS,
            rng=rng,
        )
        ambulances.append(
            {
                "ambulance_id": f"AMB-{index:03d}",
                "lat": lat,
                "lng": lng,
                "occupied": False,
                "cluster_origin_hospital": cluster_hospital,
            }
        )
    return ambulances


def generate_patients(count: int, rng: random.Random, start_time: datetime) -> list[dict[str, Any]]:
    patients: list[dict[str, Any]] = []
    used_zones: set[str] = set()
    for index in range(1, count + 1):
        severity = choose_severity(rng)
        complaint = rng.choice(COMPLAINTS_BY_SEVERITY[severity])
        lat, lng, zone = _choose_spread_patient_point(patients, used_zones, rng)
        used_zones.add(str(zone["label"]))
        call_time = start_time + timedelta(minutes=rng.randint(0, 45))
        patients.append(
            {
                "patient_id": f"CALL-{index:03d}",
                "lat": lat,
                "lng": lng,
                "severity": severity,
                "complaint": complaint,
                "call_time": call_time.isoformat(),
                "land_zone": zone["label"],
            }
        )
    return patients


def build_scenario(
    ambulances: int,
    patients: int,
    seed: int,
    start_time: str,
) -> dict[str, Any]:
    rng = random.Random(seed)
    scenario_start_time = datetime.fromisoformat(start_time)
    scenario = {
        "simulation": True,
        "seed": seed,
        "scenario_start_time": scenario_start_time.isoformat(),
        "bounding_box": HK_BOUNDING_BOX,
        "ambulances": generate_ambulances(ambulances, rng),
        "patients": generate_patients(patients, rng, scenario_start_time),
    }
    return scenario


def severity_distribution(patients: list[dict[str, Any]]) -> dict[int, int]:
    counts = Counter(int(patient["severity"]) for patient in patients)
    return {severity: counts.get(severity, 0) for severity in range(1, 6)}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate a deterministic synthetic FlowGuard routing scenario.")
    parser.add_argument("--ambulances", type=int, default=20, help="Number of synthetic ambulances to generate.")
    parser.add_argument("--patients", type=int, default=10, help="Number of synthetic patient calls to generate.")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for deterministic scenario generation.")
    parser.add_argument(
        "--start-time",
        default=DEFAULT_START_TIME,
        help="Base ISO timestamp for simulated calls. Default is fixed for deterministic output.",
    )
    parser.add_argument(
        "--out",
        default="data/processed/routing_simulation/simulated_scenario.json",
        help="Where to write the scenario JSON.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    scenario = build_scenario(
        ambulances=args.ambulances,
        patients=args.patients,
        seed=args.seed,
        start_time=args.start_time,
    )

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(scenario, indent=2), encoding="utf-8")

    BACKEND_ROUTING_DIR.mkdir(parents=True, exist_ok=True)
    backend_scenario_path = BACKEND_ROUTING_DIR / "latest_scenario.json"
    backend_scenario_path.write_text(json.dumps(scenario, indent=2), encoding="utf-8")

    severity_counts = severity_distribution(scenario["patients"])
    severity_summary = ", ".join(f"{severity}:{count}" for severity, count in severity_counts.items())

    print("FlowGuard Scenario Generator")
    print()
    print(f"Ambulances: {len(scenario['ambulances'])}")
    print(f"Patients: {len(scenario['patients'])}")
    print(f"Severity distribution: {severity_summary}")
    print(f"Output: {out_path}")
    print(f"Backend mirror: {backend_scenario_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
