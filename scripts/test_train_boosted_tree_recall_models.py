import sys
import unittest
from pathlib import Path

import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from train_boosted_tree_recall_models import (  # noqa: E402
    adjust_direction_probabilities,
    build_direction_weights,
    direction_class,
)


class TrainBoostedTreeRecallModelsTests(unittest.TestCase):
    def test_direction_class_uses_band(self):
        delta = np.array([-7.0, -2.0, 0.0, 4.0, 9.0])
        got = direction_class(delta, band=5.0)
        np.testing.assert_array_equal(got, np.array([0, 1, 1, 1, 2]))

    def test_build_direction_weights(self):
        classes = np.array([0, 1, 2, 2, 1, 0])
        got = build_direction_weights(classes, rise_weight=3.0, fall_weight=2.0, nochange_weight=1.0)
        np.testing.assert_array_equal(got, np.array([2.0, 1.0, 3.0, 3.0, 1.0, 2.0], dtype=np.float32))

    def test_adjust_direction_probabilities_boosts_rise_and_fall(self):
        probs = np.array([[0.2, 0.6, 0.2], [0.3, 0.4, 0.3]], dtype=np.float32)
        adjusted = adjust_direction_probabilities(probs, rise_boost=2.0, fall_boost=1.5)
        self.assertTrue(np.allclose(adjusted.sum(axis=1), 1.0))
        self.assertGreater(adjusted[0, 2], probs[0, 2])
        self.assertGreater(adjusted[1, 0], probs[1, 0])


if __name__ == "__main__":
    unittest.main()
