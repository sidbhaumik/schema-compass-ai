import random
import time
import unittest
from pathlib import Path

from schema_compass.catalog import Catalog
from schema_compass.engine import MatchEngine
from schema_compass.knowledge import KnowledgeBase
from schema_compass.text import MAX_GLOSSARY_TERMS, Glossary

DATA = Path(__file__).resolve().parents[1] / "benchmarks" / "synthea_omop" / "data"


def reference_extra(glossary: Glossary, tokens: list[str]) -> list[str]:
    """The original, unindexed matching: scan every rule against every position."""
    out = []
    for term, equivalent in glossary.rules:
        n = len(term)
        if any(tuple(tokens[i:i + n]) == term for i in range(len(tokens) - n + 1)):
            out.extend(equivalent)
    return out


class GlossaryTests(unittest.TestCase):
    def test_indexed_matching_gives_identical_results(self):
        rng = random.Random(7)
        words = ["person", "patient", "visit", "encounter", "concept", "identifier", "code", "end", "stop",
                 "start", "date", "source", "value", "drug", "unit"]
        pairs = [(" ".join(rng.sample(words, rng.randint(1, 2))), " ".join(rng.sample(words, rng.randint(1, 2))))
                 for _ in range(40)]
        glossary = Glossary(pairs)
        for _ in range(500):
            tokens = [rng.choice(words) for _ in range(rng.randint(0, 8))]
            self.assertEqual(glossary.extra(tokens), reference_extra(glossary, tokens), tokens)

    def test_size_cap(self):
        kb = KnowledgeBase()
        kb.add_glossary_rows([dict(term=f"t{i}", equivalent=f"e{i}") for i in range(MAX_GLOSSARY_TERMS)], "ok.csv")
        with self.assertRaises(ValueError):
            kb.add_glossary_rows([dict(term="one", equivalent="too many")], "more.csv")
        with self.assertRaises(ValueError):
            KnowledgeBase().add_glossary_rows([dict(term="x" * 101, equivalent="y")], "long.csv")

    def test_large_glossary_stays_fast(self):
        source = Catalog.from_csv(DATA / "source_metadata.csv", "source")
        target = Catalog.from_csv(DATA / "target_metadata.csv", "target")
        kb = KnowledgeBase()
        kb.add_glossary_rows([dict(term=f"term{i} word{i}", equivalent=f"equiv{i}")
                              for i in range(MAX_GLOSSARY_TERMS)], "big.csv")
        start = time.perf_counter()
        MatchEngine(source, target, knowledge=kb)
        self.assertLess(time.perf_counter() - start, 1.0)  # took ~4.4s before rules were indexed


if __name__ == "__main__":
    unittest.main()
