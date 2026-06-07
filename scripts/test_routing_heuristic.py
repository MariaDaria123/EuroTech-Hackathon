from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from routing_heuristic import assign_patients, load_hospital_pressure_records


class RoutingHeuristicTests(unittest.TestCase):
    def test_severity_five_respects_max_hospital_travel_limit(self) -> None:
        scenario = {
            "simulation": True,
            "ambulances": [
                {
                    "ambulance_id": "AMB-001",
                    "lat": 22.3000,
                    "lng": 114.1700,
                    "occupied": False,
                }
            ],
            "patients": [
                {
                    "patient_id": "CALL-001",
                    "lat": 22.3000,
                    "lng": 114.1700,
                    "severity": 5,
                    "complaint": "chest pain",
                    "call_time": "2026-06-06T08:00:00+08:00",
                }
            ],
        }
        hospitals = [
            {
                "hospital": "Near Critical",
                "lat": 22.3500,
                "lng": 114.1700,
                "district": "Test",
                "current_pressure_state": "critical",
                "predicted_pressure_state_1h": "critical",
                "predicted_pressure_state_3h": "critical",
                "current_pressure_score": 95.0,
                "predicted_pressure_score_1h": 95.0,
                "predicted_pressure_score_3h": 95.0,
            },
            {
                "hospital": "Far Low",
                "lat": 22.4100,
                "lng": 114.1700,
                "district": "Test",
                "current_pressure_state": "low",
                "predicted_pressure_state_1h": "low",
                "predicted_pressure_state_3h": "low",
                "current_pressure_score": 20.0,
                "predicted_pressure_score_1h": 20.0,
                "predicted_pressure_score_3h": 20.0,
            },
        ]

        assignments, unassigned = assign_patients(
            scenario,
            hospitals,
            speed_kmh=35.0,
            max_severity_5_hospital_minutes=20.0,
        )

        self.assertEqual(len(unassigned), 0)
        self.assertEqual(assignments[0]["hospital"], "Near Critical")

    def test_missing_prediction_fields_fall_back_cleanly(self) -> None:
        payload = {
            "hospitals": [
                {
                    "hospital": "Queen Elizabeth Hospital",
                    "current": {"minutes": 72.0, "state": "high"},
                    "forecasts": {},
                }
            ]
        }
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "pressure.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            hospitals, metadata = load_hospital_pressure_records(str(path))

        qeh = next(h for h in hospitals if h["hospital"] == "Queen Elizabeth Hospital")
        self.assertEqual(metadata["pressure_source_mode"], "flowguard_latest_json")
        self.assertEqual(qeh["current_pressure_state"], "high")
        self.assertEqual(qeh["predicted_pressure_state_1h"], "critical")
        self.assertEqual(qeh["predicted_pressure_score_1h"], 88.0)


if __name__ == "__main__":
    unittest.main()
