"""Fit the confidence calibration curves shipped in schema_compass/calibration.json.

    python -m benchmarks.calibrate                 # fit and write (needs sentence-transformers for the embedding curves)
    python -m benchmarks.calibrate --check         # print held-out calibration error, raw vs calibrated

What a calibrated score means: of the fields whose top candidate scored about S, about S% had
that candidate as the right source. Fields with no source count as wrong at whatever score they
got, because any recommendation for them is wrong. So "Use this source" (80+) should be right
about 8 times in 10, and a field under 40 more likely has no usable source than one.

Fitting data is development data only:
  * the Synthea→OMOP benchmark's development tables (never its held-out tables), and
  * the four bundled samples, with their documents (S2T sheets, Slack, notes).
The held-out tables are used only by --check and the tests, to measure the result.

One curve per setting that changes the raw score's scale: embeddings on or off, and a project
glossary on or off. Only column matches are calibrated; there are too few labeled tables (8
benchmark development tables, 28 sample tables) to fit table-level curves, so table scores are
left as they are. The benchmark contributes to the glossary curves
with its glossary and to the plain curves without it; the samples have no glossary and
contribute to both. The two sources are weighted equally so the 200-odd easy sample fields
don't drown out the benchmark's hard ones. The fit bins the fields by raw score (at least 20
per bin) and applies isotonic regression, so calibrated scores only ever go up with the raw score.
"""
from __future__ import annotations

import argparse
import csv
import json
import tempfile
from pathlib import Path

import numpy as np
from sklearn.isotonic import IsotonicRegression

from schema_compass.calibration import DEFAULT_PATH, Calibrator, curve_key
from schema_compass.catalog import Catalog
from schema_compass.engine import MatchEngine
from schema_compass.knowledge import KnowledgeBase
from schema_compass.workspace import Workspace, list_samples

from .runner import MAPPED, load_gold, load_split, select

ROOT = Path(__file__).parent
BENCHMARK = ROOT / "synthea_omop"
SAMPLES = ROOT.parent / "samples"
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
BINS = ((0, 40), (40, 60), (60, 80), (80, 101))
LEVELS = ("column",)  # table matches: too few labeled tables (36) to fit a curve, so left as is
MIN_BIN = 20         # fields per bin before isotonic smoothing
FLOOR, CEILING = 2.0, 97.0


def _benchmark_engine(embedder, glossary: bool, calibrator) -> tuple[MatchEngine, Catalog]:
    data = BENCHMARK / "data"
    source = Catalog.from_csv(data / "source_metadata.csv", "source")
    target = Catalog.from_csv(data / "target_metadata.csv", "target")
    knowledge = KnowledgeBase()
    if glossary:
        knowledge.add_path(BENCHMARK / "documents")
    return MatchEngine(source, target, knowledge=knowledge, embedder=embedder, calibrator=calibrator), target


def benchmark_points(split: str, embedder, glossary: bool, calibrator=None) -> list[tuple[str, float, int]]:
    """(level, top score, top is right, field has a source) for each benchmark field in the split."""
    calibrator = calibrator or Calibrator.identity()
    engine, target = _benchmark_engine(embedder, glossary, calibrator)
    data = BENCHMARK / "data"
    points = []
    for g in select(load_gold(data), load_split(data), split):
        table = target.find_table(g.target_table)
        if g.category == "table":
            result = engine.match_table(table, k=5)
            top = [c["source_table"]["name"].casefold() for c in result["candidates"][:1]]
            level = "table"
        else:
            result = engine.match_column(table, table.column(g.target_column), k=5)
            top = [f"{c['source_table']['name']}.{c['source_column']['name']}".casefold()
                   for c in result["candidates"][:1]]
            level = "column"
        right = g.category in MAPPED + ("table",) and bool(top) and top[0] in g.acceptable
        points.append((level, result["recommendation"]["confidence"], int(right), g.category in MAPPED + ("table",)))
    return points


def sample_points(embedder, calibrator=None) -> list[tuple[str, float, int]]:
    """(level, top score, top is right, field has a source) for every labeled field of every bundled sample."""
    calibrator = calibrator or Calibrator.identity()
    points = []
    with tempfile.TemporaryDirectory() as tmp:
        ws = Workspace(tmp)
        for manifest in list_samples(SAMPLES):
            project = ws.create_from_sample(SAMPLES / manifest["id"])
            knowledge = KnowledgeBase()
            knowledge.add_path(project.knowledge_dir)
            engine = MatchEngine(Catalog.from_csv(project.path("source"), "source"),
                                 Catalog.from_csv(project.path("target"), "target"),
                                 knowledge=knowledge, embedder=embedder, calibrator=calibrator)
            with open(SAMPLES / manifest["id"] / "gold_mappings.csv", newline="", encoding="utf-8") as handle:
                for row in csv.DictReader(handle):
                    table = engine.target.find_table(row["target_table"])
                    if row["target_column"]:
                        result = engine.match_column(table, table.column(row["target_column"]), k=3)
                        top = [(c["source_table"]["name"], c["source_column"]["name"]) for c in result["candidates"][:1]]
                        want = (row["source_table"], row["source_column"])
                        level = "column"
                    else:
                        result = engine.match_table(table, k=3)
                        top = [(c["source_table"]["name"], None) for c in result["candidates"][:1]]
                        want = (row["source_table"], None)
                        level = "table"
                    same = lambda a, b: (a or "").casefold() == (b or "").casefold()
                    right = bool(want[0]) and bool(top) and same(top[0][0], want[0]) and same(top[0][1], want[1])
                    points.append((level, result["recommendation"]["confidence"], int(right), bool(want[0])))
    return points


def fit_curve(groups: list[list[tuple[float, int]]]) -> list[list[float]]:
    """Monotone fit over equally weighted groups of (raw score, right) points, as knots.

    Points are sorted by raw score and cut into bins of at least MIN_BIN points (so no single
    lucky or unlucky field moves the curve). Each bin's accuracy is placed at its mean raw score,
    isotonic regression makes the bins non-decreasing, and the curve is flat beyond the first and
    last bins."""
    points = sorted((raw, right, 1 / len(group)) for group in groups for raw, right in group)
    xs, ys, ws = (np.array(v, dtype=float) for v in zip(*points))
    bins, start = [], 0
    while start < len(xs):
        stop = min(start + MIN_BIN, len(xs))
        while stop < len(xs) and xs[stop] == xs[stop - 1]:  # keep equal scores in one bin
            stop += 1
        if len(xs) - stop < MIN_BIN // 2:  # fold a short tail into the last bin
            stop = len(xs)
        bins.append(slice(start, stop))
        start = stop
    centers = np.array([np.average(xs[b], weights=ws[b]) for b in bins])
    rates = np.array([np.average(ys[b], weights=ws[b]) for b in bins])
    weights = np.array([ws[b].sum() for b in bins])
    rates = IsotonicRegression(y_min=0, y_max=1).fit(centers, rates, sample_weight=weights).predict(centers)
    knots = [(0.0, rates[0])] + list(zip(centers, rates)) + [(100.0, rates[-1])]
    out = []
    for x, y in knots:
        x = round(float(x), 1)
        if not out or x > out[-1][0]:
            out.append([x, round(float(np.clip(y * 100, FLOOR, CEILING)), 1)])
    # Drop knots in the middle of a flat stretch; they don't change the curve.
    return [k for i, k in enumerate(out) if i in (0, len(out) - 1) or not out[i - 1][1] == k[1] == out[i + 1][1]]


def calibration_error(points: list[tuple[float, int]]) -> float:
    """Expected calibration error in points, over the product's decision bands."""
    total, error = len(points), 0.0
    for low, high in BINS:
        band = [(s, r) for s, r in points if low <= s < high]
        if band:
            error += len(band) / total * abs(np.mean([r for _, r in band]) - np.mean([s for s, _ in band]) / 100)
    return round(error * 100, 1)


def _embedder(model: str | None):
    if not model:
        return None
    from schema_compass.index import Embedder

    return Embedder(model)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="report held-out calibration error and exit")
    parser.add_argument("--no-embeddings", action="store_true", help="skip the embedding curves")
    parser.add_argument("--out", type=Path, default=DEFAULT_PATH)
    args = parser.parse_args(argv)
    models = [None] + ([] if args.no_embeddings else [EMBEDDING_MODEL])

    if args.check:
        shipped = Calibrator.load(args.out)
        print("Held-out benchmark tables. Error in points; 'all' counts fields with no source as wrong, "
              "'with a source' matches the benchmark report.")
        for model in models:
            embedder = _embedder(model)
            for glossary in (False, True):
                raw = benchmark_points("test", embedder, glossary)
                cal = benchmark_points("test", embedder, glossary, shipped)
                for level in ("table", "column"):
                    pick = lambda pts, mapped: [(s, y) for lv, s, y, m in pts if lv == level and (m or not mapped)]
                    print(f"{curve_key(level, bool(model), glossary):32} n={len(pick(raw, False)):3}  "
                          f"all {calibration_error(pick(raw, False)):5.1f} -> {calibration_error(pick(cal, False)):5.1f}   "
                          f"with a source {calibration_error(pick(raw, True)):5.1f} -> {calibration_error(pick(cal, True)):5.1f}")
        return

    curves, counts = {}, {}
    for model in models:
        embedder = _embedder(model)
        samples = sample_points(embedder)
        for glossary in (False, True):
            dev = benchmark_points("dev", embedder, glossary)
            for level in LEVELS:
                key = curve_key(level, bool(model), glossary)
                groups = [[(s, y) for lv, s, y, _ in dev if lv == level], [(s, y) for lv, s, y, _ in samples if lv == level]]
                curves[key] = fit_curve([g for g in groups if g])
                counts[key] = dict(benchmark_dev=len(groups[0]), samples=len(groups[1]))
                print(key, counts[key], curves[key])
    meta = dict(fitted_on="Synthea→OMOP development tables + bundled samples", embedding_model=EMBEDDING_MODEL,
                points=counts, note="Regenerate with: python -m benchmarks.calibrate")
    body = ",\n".join(f'  "{k}": [' + ", ".join(json.dumps(knot) for knot in v) + "]" for k, v in curves.items())
    args.out.write_text('{\n "meta": ' + json.dumps(meta, ensure_ascii=False) + ',\n "curves": {\n' + body + "\n }\n}\n",
                        encoding="utf-8")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
