import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from train_boosted_tree_models import (  # noqa: E402
    add_wait_delta_features,
    build_tree_feature_cols,
    dir_class,
    tabularize_last_step,
)


class TrainBoostedTreeModelsTests(unittest.TestCase):
    def test_add_wait_delta_features(self):
        df = pd.DataFrame(
            {
                "hospital": ["A", "A", "A"],
                "t3p95_minutes": [10.0, 15.0, 9.0],
                "t45p95_minutes": [30.0, 45.0, 60.0],
            }
        )
        out = add_wait_delta_features(df)
        self.assertTrue(np.isnan(out.loc[0, "t3p95_minutes_delta_15m"]))
        self.assertEqual(out.loc[1, "t3p95_minutes_delta_15m"], 5.0)
        self.assertEqual(out.loc[2, "t3p95_minutes_delta_15m"], -6.0)
        self.assertEqual(out.loc[2, "t45p95_minutes_delta_30m"], 30.0)

    def test_build_tree_feature_cols_includes_delta_columns(self):
        df = pd.DataFrame(
            {
                "t3p95_minutes": [1.0],
                "manage_t1_case": [0.0],
                "manage_t2_case": [0.0],
                "lag_15m": [1.0],
                "lag_30m": [1.0],
                "lag_60m": [1.0],
                "roll_mean_1h": [1.0],
                "roll_max_1h": [1.0],
                "roll_slope_1h": [1.0],
                "roll_mean_3h": [1.0],
                "roll_max_3h": [1.0],
                "roll_slope_3h": [1.0],
                "same_hour_baseline": [1.0],
                "same_hour_dow_baseline": [1.0],
                "target_seasonal_baseline": [1.0],
                "seasonal_expected_change": [1.0],
                "system_target_mean": [1.0],
                "system_target_max": [1.0],
                "hour_sin": [0.0],
                "hour_cos": [1.0],
                "dow_sin": [0.0],
                "dow_cos": [1.0],
                "is_weekend": [0.0],
                "t3p95_minutes_delta_15m": [2.0],
                "t3p95_minutes_delta_30m": [4.0],
            }
        )
        cols = build_tree_feature_cols(df, "t3p95_minutes")
        self.assertIn("t3p95_minutes_delta_15m", cols)
        self.assertIn("t3p95_minutes_delta_30m", cols)

    def test_tabularize_last_step_appends_hospital_one_hot(self):
        sequence = np.array(
            [
                [[1.0, 2.0], [3.0, 4.0]],
                [[5.0, 6.0], [7.0, 8.0]],
            ],
            dtype=np.float32,
        )
        hospital_ids = np.array([0, 1], dtype=np.int64)
        matrix, names = tabularize_last_step(
            sequence,
            hospital_ids,
            {"Alpha Hospital": 0, "Beta Hospital": 1},
        )
        self.assertEqual(matrix.shape, (2, 4))
        self.assertEqual(names, ["hospital__Alpha_Hospital", "hospital__Beta_Hospital"])
        np.testing.assert_array_equal(matrix[0], np.array([3.0, 4.0, 1.0, 0.0], dtype=np.float32))
        np.testing.assert_array_equal(matrix[1], np.array([7.0, 8.0, 0.0, 1.0], dtype=np.float32))

    def test_dir_class_uses_band(self):
        delta = np.array([-6.0, -4.0, 0.0, 4.0, 9.0])
        got = dir_class(delta, band=5.0)
        np.testing.assert_array_equal(got, np.array([0, 1, 1, 1, 2]))


if __name__ == "__main__":
    unittest.main()
