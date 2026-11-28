"""Enabling the optional dense-embedding signal must never make the bundled samples worse.

Skipped unless the semantic extra is installed (pip install -r requirements-semantic.txt).
The first run downloads the MiniLM model (~90 MB) from the Hugging Face Hub.
"""
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

from schema_compass.evaluate import evaluate
from schema_compass.workspace import Workspace, list_samples

SAMPLES = Path(__file__).resolve().parents[1] / "samples"
MODEL = os.environ.get("SCHEMA_COMPASS_EMBEDDINGS") or "sentence-transformers/all-MiniLM-L6-v2"


def _correct(result: dict) -> dict[str, int]:
    """Labels handled correctly per level: right top-1 source, or correctly left unmatched."""
    out = {}
    for level, s in result["summary"].items():
        misses = sum(1 for m in result["misses"] if m["level"] == level)
        out[level] = s["labels"] - misses
    return out


@unittest.skipUnless(importlib.util.find_spec("sentence_transformers"), "sentence-transformers not installed")
class EmbeddingComparisonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from schema_compass.index import Embedder

        cls.tmp = tempfile.TemporaryDirectory()
        try:
            cls.embedder = Embedder(MODEL, cache_dir=Path(cls.tmp.name) / "cache")
        except OSError as exc:  # model not cached and no network
            cls.tmp.cleanup()
            raise unittest.SkipTest(f"embedding model unavailable: {exc}")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_embeddings_no_worse_than_lexical_per_sample(self):
        ws = Workspace(Path(self.tmp.name) / "ws")
        for manifest in list_samples(SAMPLES):
            with self.subTest(sample=manifest["id"]):
                project = ws.create_from_sample(SAMPLES / manifest["id"])
                gold = SAMPLES / manifest["id"] / "gold_mappings.csv"
                project.invalidate()
                lexical = evaluate(project.engine(), gold)
                project.invalidate()
                dense = evaluate(project.engine(embedder=self.embedder), gold)
                off, on = _correct(lexical), _correct(dense)
                for level in off:
                    self.assertGreaterEqual(
                        on[level], off[level],
                        f"{level}: embeddings on {on[level]} < off {off[level]}; misses with embeddings: "
                        f"{[m for m in dense['misses'] if m['level'] == level]}")


if __name__ == "__main__":
    unittest.main()
