# Benchmarks

The samples in `samples/` were written for this project, and the matcher was tuned on one of them, so they can't show how Schema Compass performs on data it has never seen. This folder holds **independent benchmarks**: real mappings made by outside experts, scored automatically.

```bash
python -m benchmarks.runner synthea_omop                  # name-similarity baseline vs Schema Compass
python -m benchmarks.runner synthea_omop --embeddings     # also with sentence-transformer embeddings
python -m benchmarks.runner synthea_omop --misses 30      # list the fields it gets wrong
python -m benchmarks.synthea_omop.build                   # regenerate the data from the pinned upstream sources
```

## Synthea → OMOP CDM v5.4

**The migration:** [Synthea](https://github.com/synthetichealth/synthea) produces realistic synthetic patient records as 18 CSV tables. The [OMOP Common Data Model](https://github.com/OHDSI/CommonDataModel) is the standard schema used across health research. The OHDSI community's [ETL-Synthea](https://github.com/OHDSI/ETL-Synthea) project documents, field by field, how its experts map one onto the other. That documentation is our answer key.

**What the matcher sees:**
- **Source:** 18 Synthea tables (253 columns) with names and data types only. Synthea's column descriptions live in its wiki, which has no clear license, so there are none. Real source systems often lack descriptions too.
- **Target:** 16 OMOP tables (254 fields) with data types and OMOP's official field guidance.
- **No team documents.** The matcher works from metadata alone.

**The answer key** (`synthea_omop/data/gold.csv`) has 227 target fields. A field counts as correct if the top suggestion is *any* column the experts list for it (some fields can come from several tables).

| Type | Fields | Meaning |
| --- | ---: | --- |
| Direct | 48 | Copied from one source column, e.g. `person.gender_source_value ← patients.gender` |
| Transformed | 43 | Derived from a source column, e.g. `person.year_of_birth ← patients.birthdate` |
| Vocabulary lookup | 21 | A code translated through the OMOP vocabulary, e.g. `condition_concept_id ← conditions.code` |
| No source | 104 | Set to a constant or left empty by the experts; should be left unmatched |
| Generated key | 11 | Surrogate keys the ETL generates, e.g. `person.person_id`; reported but not scored |

Every input is pinned to an exact upstream commit and is Apache-2.0 licensed. See [`synthea_omop/data/SOURCES.md`](synthea_omop/data/SOURCES.md) for attribution and the two corrections made to clear mistakes in the upstream documentation.

### Results

From [`synthea_omop/results.md`](synthea_omop/results.md), keyword matching with no documents (the default configuration):

| Measure | Name similarity (baseline) | Schema Compass | Schema Compass + embeddings |
| --- | ---: | ---: | ---: |
| Source table ranked first | 38% | 62% | 62% |
| Source column ranked first | 7% | 20% | 20% |
| Right column in the top 5 | 12% | 34% | 40% |
| Fields with no source left unmatched | 2% | 86% | 91% |
| Fields with no source scored 60+ (confidently wrong) | 26% | 3% | 2% |
| Calibration error (lower is better) | 53 pts | 10 pts | 8 pts |

**What this says:**
- **On unseen, description-less source metadata, the top suggestion is right for about 1 field in 5, and the right column is in the top 5 for a third to 40%.** That's far below the near-perfect results on the bundled samples, and it's the honest number to judge the tool by today.
- **It's much better than searching by name** (3× the top-1 accuracy), and it's **rarely confidently wrong**. It correctly says "no reliable source" for 86–91% of fields that have none, where a name search confidently proposes something for 26% of them.
- **Its confidence is cautious but meaningful.** Most answers score under 40, the "no reliable source" range. Scores of 60–80 were right 83% of the time.

### Why it misses (90 of 112 fields)

| Cause | Misses | Example |
| --- | ---: | --- |
| The right source table was ranked first, but a column from another table won | 44 | `condition_end_date` → `payer_transitions.end_date` instead of `conditions.stop` |
| The target table was matched to the wrong source table | 38 | `death` → `claims_transactions` instead of `encounters` |
| The right table, but the wrong column in it | 8 | |

Overlapping with those causes, **63 misses come down to domain vocabulary** that differs between the two standards: *person* vs *patient* (11), *visit* vs *encounter* (12), *end* vs *stop* (12), `*_concept_id` and `*_source_value` vs `code` (18), and date naming (10).

### What would improve it

1. **Respect the matched table.** When a source table clearly matches the target table, prefer its columns over look-alikes elsewhere (44 misses).
2. **A project glossary.** Let teams upload their own word equivalences, such as `person = patient` or `visit = encounter`, as a document. Domain vocabulary shouldn't be hard-coded into the matcher (63 misses involve it).
3. **Source descriptions.** Adding even short descriptions to source metadata is the single biggest input-side improvement.

To avoid tuning to the test, these benchmark tables should be split into a development half (used while improving the matcher) and a held-out half (only scored), before any of these changes.

## Regression guard

`tests/test_benchmarks.py` runs the benchmark in CI and fails if accuracy drops below the floors recorded here.
