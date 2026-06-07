from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from routing_data import HOSPITAL_LOCATIONS
from simulation_generator import (
    AMBULANCE_CLUSTER_HOSPITALS,
    AMBULANCE_CLUSTER_MIN_RADIUS,
    PATIENT_LAND_ZONES,
    build_scenario,
)


class SimulationGeneratorTests(unittest.TestCase):
    def test_build_scenario_is_deterministic_for_same_seed(self) -> None:
        first = build_scenario(ambulances=3, patients=4, seed=42, start_time="2026-06-06T08:00:00+08:00")
        second = build_scenario(ambulances=3, patients=4, seed=42, start_time="2026-06-06T08:00:00+08:00")

        self.assertEqual(first, second)
        self.assertTrue(first["simulation"])
        self.assertEqual(len(first["ambulances"]), 3)
        self.assertEqual(len(first["patients"]), 4)

    def test_ambulances_cluster_around_target_hospitals(self) -> None:
        scenario = build_scenario(ambulances=20, patients=1, seed=7, start_time="2026-06-06T08:00:00+08:00")
        anchors = {name: HOSPITAL_LOCATIONS[name] for name in AMBULANCE_CLUSTER_HOSPITALS}
        seen_clusters = set()

        for ambulance in scenario["ambulances"]:
            cluster_name = ambulance["cluster_origin_hospital"]
            seen_clusters.add(cluster_name)
            cluster = anchors[cluster_name]
            distance = math.hypot(ambulance["lat"] - cluster["lat"], ambulance["lng"] - cluster["lng"])
            self.assertLess(distance, 0.03)
            self.assertGreaterEqual(distance, AMBULANCE_CLUSTER_MIN_RADIUS - 0.0002)

        self.assertEqual(seen_clusters, set(AMBULANCE_CLUSTER_HOSPITALS))

    def test_patients_stay_close_to_inland_land_zones(self) -> None:
        scenario = build_scenario(ambulances=1, patients=25, seed=99, start_time="2026-06-06T08:00:00+08:00")

        for patient in scenario["patients"]:
            nearest_distance = min(
                math.hypot(patient["lat"] - zone["lat"], patient["lng"] - zone["lng"])
                for zone in PATIENT_LAND_ZONES
            )
            self.assertLess(nearest_distance, 0.03)

    def test_patients_use_distinct_land_zones_when_possible(self) -> None:
        patient_count = min(10, len(PATIENT_LAND_ZONES))
        scenario = build_scenario(
            ambulances=1,
            patients=patient_count,
            seed=123,
            start_time="2026-06-06T08:00:00+08:00",
        )

        used_zones = {patient["land_zone"] for patient in scenario["patients"]}
        self.assertEqual(len(used_zones), patient_count)


if __name__ == "__main__":
    unittest.main()
