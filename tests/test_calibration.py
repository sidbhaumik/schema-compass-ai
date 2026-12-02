import json
import unittest
from pathlib import Path

from schema_compass.calibration import DEFAULT_PATH, Calibrator, curve_key
from schema_compass.catalog import Catalog
from schema_compass.engine import MatchEngine

SAMPLE = Path(__file__).resolve().parents[1] / "samples" / "retail-acquisition"


class CalibratorTests(unittest.TestCase):
    def test_shipped_curves_are_monotone_and_complete(self):
        data = json.loads(DEFAULT_PATH.read_text(encoding="utf-8"))
        shipped = Calibrator.load()
        for embeddings in (False, True):
            for glossary in (False, True):
                key = curve_key("column", embeddings, glossary)
                self.assertIn(key, data["curves"])
                values = [shipped(x, key) for x in range(0, 101)]
                self.assertEqual(values, sorted(values), key)
                self.assertTrue(all(0 <= v <= 100 for v in values))
        self.assertFalse(shipped.has(curve_key("table", False, False)))  # too few tables to calibrate

    def test_interpolation_and_identity(self):
        cal = Calibrator({"k": [[0, 10], [50, 30], [100, 90]]})
        self.assertEqual(cal(25, "k"), 20)
        self.assertEqual(cal(75, "missing"), 75)
        self.assertEqual(Calibrator.identity()(42.5, "k"), 42.5)
        with self.assertRaises(ValueError):
            Calibrator({"k": [[50, 1], [10, 2]]})

    def test_engine_keeps_raw_score_and_order(self):
        source = Catalog.from_csv(SAMPLE / "source_metadata.csv", "source")
        target = Catalog.from_csv(SAMPLE / "target_metadata.csv", "target")
        squash = Calibrator({curve_key("column", False, False): [[0, 0], [100, 50]]})
        table = target.find_table("lumen.sales.orders")
        column = table.columns[0]
        raw = MatchEngine(source, target, calibrator=Calibrator.identity()).match_column(table, column)
        cal = MatchEngine(source, target, calibrator=squash).match_column(table, column)
        self.assertEqual([c["source_column"]["name"] for c in raw["candidates"]],
                         [c["source_column"]["name"] for c in cal["candidates"]])
        for a, b in zip(raw["candidates"], cal["candidates"]):
            self.assertEqual(b["raw_score"], a["score"])
            self.assertAlmostEqual(b["score"], a["score"] / 2, delta=0.1)
        self.assertAlmostEqual(cal["recommendation"]["confidence"], raw["recommendation"]["confidence"] / 2, delta=0.1)


if __name__ == "__main__":
    unittest.main()
