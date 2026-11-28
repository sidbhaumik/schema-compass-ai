"""Run a benchmark: compare matching systems against an expert answer key.

    python -m benchmarks.runner synthea_omop                 # keyword matching + name baseline
    python -m benchmarks.runner synthea_omop --embeddings    # also with sentence-transformer embeddings
    python -m benchmarks.runner synthea_omop --write         # save results.md / results.json

A benchmark folder holds source_metadata.csv, target_metadata.csv and gold.csv. Each gold row is
one target field with every acceptable source column ("table.column|table.column") and a
category: direct, transformed, vocabulary_lookup (has a source) or no_source / generated_key
(should be left unmatched). Category "table" rows list the acceptable source tables.
"""
from __future__ import annotations

import argparse
import csv
import difflib
import json
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from schema_compass.catalog import Catalog
from schema_compass.engine import MatchEngine
from schema_compass.knowledge import KnowledgeBase
from schema_compass.text import normalize

ROOT = Path(__file__).parent
ABSTAIN_BELOW = 40.0          # the product's "No reliable source found" threshold
MAPPED = ("direct", "transformed", "vocabulary_lookup")
BINS = ((0, 40), (40, 60), (60, 80), (80, 101))


@dataclass
class Prediction:
    ranked: list[str]          # "table.column" (or "table" for table-level), best first
    confidence: float          # 0-100 score of the top candidate
    seconds: float = 0.0


@dataclass
class GoldRow:
    target_table: str
    target_column: str
    category: str
    acceptable: set[str] = field(default_factory=set)


def load_gold(folder: Path) -> list[GoldRow]:
    with open(folder / "gold.csv", newline="", encoding="utf-8") as handle:
        return [GoldRow(r["target_table"], r["target_column"], r["category"],
                        {s.casefold() for s in r["acceptable_sources"].split("|") if s})
                for r in csv.DictReader(handle)]


# --------------------------------------------------------------------------- systems
class SchemaCompassSystem:
    def __init__(self, source: Catalog, target: Catalog, embedder=None, label="Schema Compass"):
        self.label = label
        self.engine = MatchEngine(source, target, knowledge=KnowledgeBase(), embedder=embedder)
        self.target = target

    def column(self, table: str, column: str, k: int = 10) -> Prediction:
        start = time.perf_counter()
        t = self.target.find_table(table)
        result = self.engine.match_column(t, t.column(column), k=k)
        ranked = [f"{c['source_table']['name']}.{c['source_column']['name']}".casefold() for c in result["candidates"]]
        return Prediction(ranked, result["recommendation"]["confidence"], time.perf_counter() - start)

    def table(self, table: str, k: int = 5) -> Prediction:
        start = time.perf_counter()
        result = self.engine.match_table(self.target.find_table(table), k=k)
        ranked = [c["source_table"]["name"].casefold() for c in result["candidates"]]
        return Prediction(ranked, result["recommendation"]["confidence"], time.perf_counter() - start)


class NameSimilarityBaseline:
    """What a careful search by column name alone would find: string similarity of the
    (abbreviation-expanded) names, across every source column. No types, context or documents."""

    label = "Name similarity (baseline)"

    def __init__(self, source: Catalog, target: Catalog):
        self.target = target
        self.columns = [(f"{c.table.name}.{c.name}".casefold(), normalize(c.name, synonyms=False)) for c in source.columns]
        self.tables = [(t.name.casefold(), normalize(t.short_name, synonyms=False)) for t in source.tables]

    @staticmethod
    def _rank(query: str, pool: list[tuple[str, str]], k: int) -> Prediction:
        start = time.perf_counter()
        scored = sorted(((difflib.SequenceMatcher(None, query, text).ratio(), ref) for ref, text in pool), reverse=True)
        return Prediction([ref for _, ref in scored[:k]], scored[0][0] * 100 if scored else 0.0, time.perf_counter() - start)

    def column(self, table: str, column: str, k: int = 10) -> Prediction:
        return self._rank(normalize(column, synonyms=False), self.columns, k)

    def table(self, table: str, k: int = 5) -> Prediction:
        return self._rank(normalize(self.target.find_table(table).short_name, synonyms=False), self.tables, k)


# --------------------------------------------------------------------------- metrics
def evaluate(system, gold: list[GoldRow]) -> dict:
    rows = []
    for g in gold:
        p = system.table(g.target_table) if g.category == "table" else system.column(g.target_table, g.target_column)
        hit_rank = next((i for i, ref in enumerate(p.ranked, 1) if ref in g.acceptable), None)
        rows.append(dict(table=g.target_table, column=g.target_column, category=g.category,
                         top=p.ranked[0] if p.ranked else None, confidence=round(p.confidence, 1),
                         rank=hit_rank, abstained=p.confidence < ABSTAIN_BELOW, seconds=p.seconds,
                         acceptable=sorted(g.acceptable)))
    return dict(system=system.label, summary=summarize(rows), rows=rows)


def _rate(n: int, d: int) -> dict:
    return dict(n=n, of=d, rate=round(n / d, 3) if d else None)


def summarize(rows: list[dict]) -> dict:
    tables = [r for r in rows if r["category"] == "table"]
    mapped = [r for r in rows if r["category"] in MAPPED]
    unmapped = [r for r in rows if r["category"] == "no_source"]
    generated = [r for r in rows if r["category"] == "generated_key"]
    top1 = lambda rs: sum(r["rank"] == 1 for r in rs)
    within = lambda rs, k: sum(r["rank"] is not None and r["rank"] <= k for r in rs)
    summary = dict(
        table_top1=_rate(top1(tables), len(tables)),
        column_top1=_rate(top1(mapped), len(mapped)),
        column_top1_confident=_rate(sum(r["rank"] == 1 and not r["abstained"] for r in mapped), len(mapped)),
        column_recall_at_3=_rate(within(mapped, 3), len(mapped)),
        column_recall_at_5=_rate(within(mapped, 5), len(mapped)),
        column_mrr=round(sum(1 / r["rank"] for r in mapped if r["rank"]) / len(mapped), 3) if mapped else None,
        no_source_left_unmatched=_rate(sum(r["abstained"] for r in unmapped), len(unmapped)),
        no_source_confidently_wrong=_rate(sum(r["confidence"] >= 60 for r in unmapped), len(unmapped)),
        generated_key_left_unmatched=_rate(sum(r["abstained"] for r in generated), len(generated)),
        by_category={c: dict(top1=_rate(top1([r for r in mapped if r["category"] == c]),
                                         sum(r["category"] == c for r in mapped)),
                             recall_at_3=_rate(within([r for r in mapped if r["category"] == c], 3),
                                               sum(r["category"] == c for r in mapped)))
                     for c in MAPPED},
        ms_per_lookup=round(1000 * sum(r["seconds"] for r in rows) / len(rows), 1) if rows else None,
    )
    # Calibration on fields that have a source: does a score band's accuracy match its scores?
    calibration, ece = [], 0.0
    for low, high in BINS:
        band = [r for r in mapped if low <= r["confidence"] < high]
        if band:
            accuracy = top1(band) / len(band)
            mean_conf = sum(r["confidence"] for r in band) / len(band) / 100
            ece += len(band) / len(mapped) * abs(accuracy - mean_conf)
            calibration.append(dict(band=f"{low}-{min(high, 100)}", fields=len(band),
                                    mean_confidence=round(mean_conf * 100, 1), actual_accuracy=round(accuracy * 100, 1)))
    summary["calibration"] = calibration
    summary["expected_calibration_error"] = round(ece * 100, 1) if mapped else None
    # One overall decision score: right source with a usable confidence, or correctly no source.
    decided = mapped + unmapped
    summary["correct_decisions"] = _rate(sum((r["category"] in MAPPED and r["rank"] == 1 and not r["abstained"])
                                             or (r["category"] == "no_source" and r["abstained"]) for r in decided),
                                         len(decided))
    return summary


# --------------------------------------------------------------------------- reporting
def pct(rate: dict | None) -> str:
    if not rate or rate.get("rate") is None:
        return "–"
    return f"{rate['rate'] * 100:.0f}% ({rate['n']}/{rate['of']})"


def markdown(benchmark: str, results: list[dict]) -> str:
    lines = [f"# Benchmark results: {benchmark}", "",
             "| Measure | " + " | ".join(r["system"] for r in results) + " |",
             "| --- | " + " | ".join("---:" for _ in results) + " |"]
    measures = [
        ("Source table ranked first", lambda s: pct(s["table_top1"])),
        ("Source column ranked first", lambda s: pct(s["column_top1"])),
        ("... and confident enough to recommend (40+)", lambda s: pct(s["column_top1_confident"])),
        ("Right column in the top 3", lambda s: pct(s["column_recall_at_3"])),
        ("Right column in the top 5", lambda s: pct(s["column_recall_at_5"])),
        ("Mean reciprocal rank", lambda s: f"{s['column_mrr']:.2f}"),
        ("Fields with no source left unmatched", lambda s: pct(s["no_source_left_unmatched"])),
        ("Fields with no source scored 60+ (confidently wrong)", lambda s: pct(s["no_source_confidently_wrong"])),
        ("Correct decisions overall", lambda s: pct(s["correct_decisions"])),
        ("Calibration error (lower is better)", lambda s: f"{s['expected_calibration_error']:.1f} pts"),
        ("Time per lookup", lambda s: f"{s['ms_per_lookup']:.0f} ms"),
    ]
    for label, get in measures:
        lines.append(f"| {label} | " + " | ".join(get(r["summary"]) for r in results) + " |")
    for r in results:
        s = r["summary"]
        lines += ["", f"## {r['system']}", "", "| Mapping type | Ranked first | In top 3 |", "| --- | ---: | ---: |"]
        for c, v in s["by_category"].items():
            lines.append(f"| {c.replace('_', ' ')} | {pct(v['top1'])} | {pct(v['recall_at_3'])} |")
        lines += ["", "| Confidence band | Fields | Average confidence | Actually correct |", "| --- | ---: | ---: | ---: |"]
        for b in s["calibration"]:
            lines.append(f"| {b['band']} | {b['fields']} | {b['mean_confidence']:.0f}% | {b['actual_accuracy']:.0f}% |")
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("benchmark", help="folder under benchmarks/, e.g. synthea_omop")
    parser.add_argument("--embeddings", nargs="?", const="sentence-transformers/all-MiniLM-L6-v2",
                        help="also run with a sentence-transformer model")
    parser.add_argument("--write", action="store_true", help="save results.md and results.json")
    parser.add_argument("--misses", type=int, default=0, help="print the first N Schema Compass misses")
    args = parser.parse_args(argv)
    folder = ROOT / args.benchmark / "data"
    source = Catalog.from_csv(folder / "source_metadata.csv", "source")
    target = Catalog.from_csv(folder / "target_metadata.csv", "target")
    gold = load_gold(folder)
    systems = [NameSimilarityBaseline(source, target), SchemaCompassSystem(source, target)]
    if args.embeddings:
        from schema_compass.index import Embedder

        systems.append(SchemaCompassSystem(source, target, Embedder(args.embeddings),
                                           label="Schema Compass + embeddings"))
    results = [evaluate(s, gold) for s in systems]
    report = markdown(args.benchmark, results)
    print(report)
    if args.misses:
        for r in [r for r in results[1]["rows"] if r["category"] in MAPPED and r["rank"] != 1][:args.misses]:
            print(f"MISS {r['table'].split('.')[-1]}.{r['column']} [{r['category']}] got {r['top']} "
                  f"({r['confidence']}), rank of right answer: {r['rank']}, expected {r['acceptable']}")
    if args.write:
        out = ROOT / args.benchmark
        (out / "results.md").write_text(report, encoding="utf-8")
        slim = [dict(system=r["system"], summary=r["summary"]) for r in results]
        (out / "results.json").write_text(json.dumps(slim, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
