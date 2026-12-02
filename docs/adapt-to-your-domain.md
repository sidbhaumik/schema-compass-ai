# Adapting Schema Compass to your domain

Schema Compass has no industry built in. It learns your vocabulary from what you give it. This guide is for teams applying it to their own kind of migration, such as healthcare standards, ERP consolidation or a SaaS warehouse rebuild, who want to know how well it works there and how to make it better.

## 1. Measure it on your own fields first

The bundled samples flatter the matcher, and the [independent benchmark](../benchmarks/README.md) is one domain. Before relying on it for a program, label a small set from your own migration:

1. Pick 50 to 100 target fields. Include easy ones, look-alikes (two plausible sources) and fields that have **no** source.
2. Write the answers in a CSV with `target_table,target_column,source_table,source_column`. Leave the source blank when there's no source; a row with a blank `target_column` labels the table itself. Copy the format of [`samples/retail-acquisition/gold_mappings.csv`](../samples/retail-acquisition/gold_mappings.csv).
3. Point [`schema-compass.toml`](../schema-compass.toml) at your metadata (CSV files, a Snowflake export table or Unity Catalog), and list your documents under `[knowledge] paths`.
4. Run the evaluation:
   ```bash
   python -m schema_compass.cli evaluate --gold your_labels.csv
   python -m schema_compass.cli evaluate --gold your_labels.csv --no-knowledge   # without your documents
   ```
   It reports top-1 accuracy, recall@3, and whether no-source fields are correctly left unmatched.

Compare the results with the benchmark's (31% ranked first from metadata alone, 60–73% with a glossary) to see where your data sits.

## 2. Write a glossary

The benchmark's biggest single gain came from a 10-line glossary of words that differ between the two systems. Create a CSV with `term,equivalent` columns (optional `notes`) and upload it like any other document:

```csv
term,equivalent,notes
person,patient,The target calls them a person; the source calls them a patient
visit,encounter,
end,stop,End dates in the target; STOP columns in the source
concept_id,code,Concept ids are looked up from the source code
```

- **Terms can span several words.** Separate several equivalents with `|`. Underscores and spaces are treated alike (`concept_id` = "concept id").
- **Only list words that genuinely differ between the two systems.** Common abbreviations such as `CUST`, `AMT` or `DT` are already expanded.
- **Write it from what you observe**, such as misses on fields you've already reviewed, not from the answers you're about to test. Otherwise your accuracy measurement will flatter itself; that happened once on this project's benchmark.
- **Watch the trade-off.** On the benchmark, a glossary lowered how often no-source fields were left unmatched (98% → 66% with calibrated scores), because pairs like `race_concept_id` and `race_source_concept_id` start to look alike. They mostly land in "Possible source, needs research". Check a few no-source fields after adding one.

A project can hold up to 2,000 equivalences.

## 3. Feed it your team's knowledge

Earlier mapping work is the strongest evidence:
- **Previous S2T sheets** (`.csv` / `.xlsx`): explicit mappings are treated as strong evidence.
- **Slack channel exports** (`.json`): decisions like "use X, not Y" and warnings like "X is deprecated".
- **Notes and data dictionaries** (`.md` / `.txt`).
- **Approved decisions**: export them from **Decisions** as an S2T sheet and upload it into the next project or wave.

See [how documents become evidence](how-it-works.md#how-documents-become-evidence).

## 4. Enrich the metadata

Descriptions and business names are the strongest signals, and the benchmark's source metadata had none. The upload quality report shows what share of columns has them. Even short descriptions on the most important source tables help.

## 5. Add your scenario as a sample or benchmark

- **Sample:** a folder under `samples/` with metadata, documents, an answer key and a `sample.json` manifest. It then appears under **New** in the app. See [`samples/README.md`](../samples/README.md).
- **Benchmark:** a folder under `benchmarks/` with `source_metadata.csv`, `target_metadata.csv` and `gold.csv`. Split it into development and held-out tables before tuning anything. See [`benchmarks/README.md`](../benchmarks/README.md).

Contributions of public, expert-made mappings from other domains are welcome. See [CONTRIBUTING.md](../CONTRIBUTING.md).

## 6. Tune with care

`Weights` in [`engine.py`](../schema_compass/engine.py) controls how signals are combined. If you change it, refit the confidence curves with `python -m benchmarks.calibrate` (it uses only development data), then check your labeled fields, the samples and the benchmark's held-out tables. CI fails if the benchmark drops below its floors. Tuning on the same fields you score yourself on gives misleadingly good numbers.
