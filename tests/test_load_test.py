import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import load_test


class LoadTestUnits(unittest.TestCase):
    def test_percentile(self):
        self.assertEqual(load_test.percentile([], 95), None)
        self.assertEqual(load_test.percentile([1, 2, 3, 4], 50), 2)
        self.assertEqual(load_test.percentile([1, 2, 3, 4], 95), 4)

    def test_phase_plan_ramp_spike_recovery(self):
        phases = load_test.phase_plan(ramp_seconds=60, step=10,
                                      max_concurrency=30, spike_concurrency=10,
                                      spike_seconds=10, step_seconds=10)
        self.assertEqual([p["concurrency"] for p in phases], [10, 20, 30, 10, 10])
        self.assertEqual([p["name"] for p in phases],
                         ["ramp-10", "ramp-20", "ramp-30", "spike", "recovery"])
        # 60s ramp split evenly across the three ramp levels.
        self.assertEqual([p["seconds"] for p in phases[:3]], [20.0, 20.0, 20.0])

    def test_phase_plan_rejects_bad_concurrency(self):
        with self.assertRaises(ValueError):
            load_test.phase_plan(60, step=10, max_concurrency=5,
                                 spike_concurrency=10, spike_seconds=10,
                                 step_seconds=10)

    def test_summarize_counts_errors_and_latency(self):
        rows = [{"status": 200, "latency_s": 0.1, "ttfb_s": 0.05},
                {"status": 200, "latency_s": 0.3, "ttfb_s": 0.1},
                {"status": 500, "latency_s": 0.2, "ttfb_s": None}]
        out = load_test.summarize(rows)
        self.assertEqual((out["requests"], out["ok"], out["errors"]), (3, 2, 1))
        self.assertAlmostEqual(out["error_rate"], 1 / 3)
        self.assertAlmostEqual(out["latency_s"]["mean"], 0.2)
        self.assertEqual(out["latency_s"]["p95"], 0.3)


if __name__ == "__main__":
    unittest.main()
