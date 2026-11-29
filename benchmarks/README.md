# Benchmarks

The samples in `samples/` were written for this project, and the matcher was tuned on one of them, so they can't show how Schema Compass performs on data it has never seen. This folder holds **independent benchmarks**: real mappings made by outside experts, scored automatically.

```bash
python -m benchmarks.runner synthea_omop                  # name-similarity baseline vs Schema Compass
python -m benchmarks.runner synthea_omop --embeddings     # also with sentence-transformer embeddings
python -m benchmarks.runner synthea_omop --split dev --misses 30   # list dev-split fields it gets wrong
python -m benchmarks.runner synthea_omop --split test     # held-out tables only (score, don't study)
python -m benchmarks.runner synthea_omop --embeddings --write   # refresh results.md for dev, test and all
python -m benchmarks.synthea_omop.build                   # regenerate the data from the pinned upstream sources
```

## Synthea → OMOP CDM v5.4

**The migration:** [Synthea](https://github.com/synthetichealth/synthea) produces realistic synthetic patient records as 18 CSV tables. The [OMOP Common Data Model](https://github.com/OHDSI/CommonDataModel) is the standard schema used across health research. The OHDSI community's [ETL-Synthea](https://github.com/OHDSI/ETL-Synthea) project documents, field by field, how its experts map one onto the other. That documentation is our answer key.

**What the matcher sees:**
- **Source:** 18 Synthea tables (253 columns) with names and data types only. Synthea's column descriptions live in its wiki, which has no clear license, so there are none. Real source systems often lack descriptions too.
- **Target:** 16 OMOP tables (254 fields) with data types and OMOP's official field guidance.
- **No team documents by default.** One optional document is included: a 10-line project glossary, [`synthea_omop/documents/omop_synthea_glossary.csv`](synthea_omop/documents/omop_synthea_glossary.csv) (`person,patient`, `visit,encounter`, `end,stop`, `concept_id,code` and so on). Results are reported with and without it ("+ documents").

**The answer key** (`synthea_omop/data/gold.csv`) has 227 target fields. A field counts as correct if the top suggestion is *any* column the experts list for it (some fields can come from several tables).

| Type | Fields | Meaning |
| --- | ---: | --- |
| Direct | 48 | Copied from one source column, e.g. `person.gender_source_value ← patients.gender` |
| Transformed | 43 | Derived from a source column, e.g. `person.year_of_birth ← patients.birthdate` |
| Vocabulary lookup | 21 | A code translated through the OMOP vocabulary, e.g. `condition_concept_id ← conditions.code` |
| No source | 104 | Set to a constant or left empty by the experts; should be left unmatched |
| Generated key | 11 | Surrogate keys the ETL generates, e.g. `person.person_id`; reported but not scored |

Every input is pinned to an exact upstream commit and is Apache-2.0 licensed. See [`synthea_omop/data/SOURCES.md`](synthea_omop/data/SOURCES.md) for attribution and the two corrections made to clear mistakes in the upstream documentation.

### Development and held-out tables

The 16 OMOP tables are split once into two halves of 8 ([`synthea_omop/data/split.csv`](synthea_omop/data/split.csv)), balanced by mapping type:

| Half | Tables | Direct | Transformed | Vocabulary lookup | No source |
| --- | --- | ---: | ---: | ---: | ---: |
| Development | cost, death, device_exposure, location, measurement, observation, payer_plan_period, person | 24 | 23 | 13 | 60 |
| Held-out test | care_site, condition_occurrence, drug_exposure, observation_period, procedure_occurrence, provider, visit_detail, visit_occurrence | 24 | 20 | 8 | 44 |

`balanced_split` in `runner.py` produces the split deterministically: tables are taken largest first, and each goes to the half that keeps the per-type counts closest. A test checks the committed file matches it. Changes to the matcher are made while looking only at development misses. The held-out half is only scored. The split was made, and the baseline recorded, before any matcher change.

### Results

From [`synthea_omop/results.md`](synthea_omop/results.md). **Held-out tables** (52 fields with a source, 44 without), keyword matching:

| Measure | Name similarity | Before | Now | Now + glossary | Now + glossary + embeddings |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source table ranked first | 38% | 62% | 62% | 62% | 75% |
| Source column ranked first | 2% | 12% | **31%** | **60%** | **73%** |
| Right column in the top 5 | 2% | 33% | **62%** | **65%** | **85%** |
| ... ranked first and confident enough to recommend (40+) | 2% | 8% | 8% | 33% | |
| Fields with no source left unmatched | 4% | 96% | 98% | **80%** | 93% |
| Fields with no source scored 60+ (confidently wrong) | 20% | 2% | 2% | 2% | 2% |
| Calibration error (lower is better) | 59 pts | 21 pts | 8 pts | **24 pts** | 40 pts |

> **Correction.** The first version of these results reported 83% with the glossary. Two glossary entries, `care_site = organization` and `drug = medication`, had been written from a miss analysis that included held-out tables, and each spells out a held-out answer. With those removed, the glossary uses only vocabulary the development tables need, and the honest held-out figure is 60% (73% with embeddings). The table-level gain the leaked entries produced (62% → 88%) disappears. A test checks that those entries stay out, but the rule itself is a review discipline: a benchmark glossary may only use what development misses reveal.

**All 16 tables** (112 fields with a source, 104 without):

| Measure | Name similarity | Before | Now | Now + glossary | Now + embeddings | Now + embeddings + glossary |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Source table ranked first | 38% | 62% | 62% | 69% | 69% | 75% |
| Source column ranked first | 7% | 20% | 39% | 64% | 42% | 72% |
| Right column in the top 5 | 12% | 34% | 62% | 72% | 67% | 82% |
| Fields with no source left unmatched | 2% | 86% | 89% | 81% | 94% | 90% |
| Fields with no source scored 60+ (confidently wrong) | 26% | 3% | 3% | 3% | 3% | 3% |
| Calibration error (lower is better) | 53 pts | 10 pts | 16 pts | 26 pts | 21 pts | 38 pts |

"Before" is the matcher at the time the benchmark was added. "Now" includes three changes, all made by looking only at development misses:

1. **The matched table counts.** A candidate column whose table scores well below the best-matched source table is scaled down (to 40% at 60% of the best table's score or lower). This is relative, so it still works when every table score is low. Before, the fixed `min_parent_table` cut-off treated most tables alike here.
2. **Generic column names are read with their table.** A source column named only by its role (`ID`, `CODE`, `NAME`, `DESCRIPTION`) and shared by several tables is compared as "patients id" rather than "id". Names that carry an entity, such as `ORD_NBR` or `PATIENT`, are left alone.
3. **Project glossary.** A team can upload a CSV with `term,equivalent` columns like any other document. Its equivalences feed name and description matching for that project only. Nothing medical is built into the matcher. A project can hold up to 2,000 equivalences. Terms are looked up by their first word, so a full glossary adds almost nothing to matching time.

**What this says:**
- **Without any documents, the right column is now in the top 5 for about 60% of held-out fields, up from a third, and ranked first for 31%, up from 12%.** Misses where another table's column beat the matched table's own column fell from 44 to 12 across the benchmark.
- **A 10-line glossary is the biggest lever.** With it, the top suggestion is right for 60% of held-out fields (73% with embeddings), and the right column is in the top 5 for 85% with both. Writing down a handful of vocabulary differences is worth doing on any migration.
- **What got worse:**
  - **Scores are more cautious than they should be.** With the glossary, calibration error is 24 points on held-out tables (26 across all tables, up from 10). Without it, held-out calibration improved (21 → 8), but across all tables it rose from 10 to 16. The reason is the same in both: more right answers now score under 40. With the glossary, 14 of the 31 held-out answers scored under 40 (45%) were correct, so "under 40" doesn't reliably mean "probably wrong". Read the ranking, not just the score, until confidence is recalibrated.
  - **The glossary makes it worse at leaving no-source fields unmatched.** On held-out tables that fell from 98% to 80%. Fields such as `race_source_concept_id` (no source) and `race_concept_id` (from `patients.race`) look the same once `concept_id = code`, and metadata alone can't tell them apart. It still rarely scores them 60 or above (2%).
  - **Embeddings add little now** (39% → 42% ranked first across all tables). With the glossary, they help ranking slightly but hurt calibration.

### Why it still misses

Across all 16 tables:

| Cause | Misses (no documents) | Misses (with glossary) | Example |
| --- | ---: | ---: | --- |
| The target table was matched to the wrong source table | 33 | 24 | `death` → `observations` instead of `encounters` |
| The right table, but the wrong column in it | 23 | 9 | `condition_end_date` → `conditions.start` instead of `stop` (without the glossary) |
| The right table ranked first, but a column from another table won | 12 | 7 | `location_source_value` → `observations.value` instead of `patients.zip` |

### What would improve it

1. **Recalibrate confidence** now that rankings are better, so scores again mean what they say. The no-source fields that the glossary makes look like real ones need a better signal than names.
2. **Wrong-table matches.** Several OMOP tables are built from a Synthea table with a different name (`death` from `encounters`, `measurement` from `observations` and `procedures`, `cost` from five tables). Only documents, or S2T rows from an earlier wave, can bridge those.
3. **Source descriptions.** Adding even short descriptions to source metadata is still the single biggest input-side improvement.

## Bundled samples (regression checks)

The four samples in `samples/` were written for this project, so they show the matcher's behavior on the cases they were designed to exercise, not its accuracy on unseen data. Use the Synthea → OMOP results above for that.

Every sample has a hand-labeled answer key (`gold_mappings.csv`). `python -m schema_compass.cli evaluate` reports top-1 accuracy, recall@3, and whether target columns with no source are correctly left unmatched. Results without and with each sample's reference documents:

| Sample | Tables correct | Columns correct | Right column in top 3 | No-source columns left unmatched |
| --- | ---: | ---: | ---: | ---: |
| Retail acquisition | 9/9 → 9/9 | 66/66 → 66/66 | 66/66 → 66/66 | 6/6 → 6/6 |
| SaaS product analytics | 5/5 → 5/5 | 33/34 → 34/34 | 34/34 → 34/34 | 4/5 → 5/5 |
| Clinic network EHR | 7/7 → 7/7 | 38/40 → 39/40 | 40/40 → 40/40 | 1/1 → 1/1 |
| People analytics (HR) | 5/5 → 5/5 | 35/37 → 37/37 | 37/37 → 37/37 | 2/2 → 2/2 |

The one remaining clinic miss is correct but low-confidence (`SCHEDULED_AT` ← `APPT_TS`, scored below 40), so it's counted as unmatched.

With [embeddings](../docs/configuration.md#embeddings) turned on (`all-MiniLM-L6-v2`, documents loaded), every sample is at least as accurate as keyword-only matching, and the clinic sample improves:

| Sample | Tables correct | Columns correct | Right column in top 3 | No-source columns left unmatched |
| --- | ---: | ---: | ---: | ---: |
| Retail acquisition | 9/9 | 66/66 | 66/66 | 6/6 |
| SaaS product analytics | 5/5 | 34/34 | 34/34 | 5/5 |
| Clinic network EHR | 7/7 | 40/40 | 40/40 | 1/1 |
| People analytics (HR) | 5/5 | 37/37 | 37/37 | 2/2 |

Embeddings measure topical closeness, not field role, so the blend is conservative:
- Only the business name and description are embedded. Physical names and datatypes are already scored by the keyword and type checks.
- The dense score gets a modest share (20%), and a cosine of 0.30 or below counts as no signal. Same-domain fields that are related but wrong often score 0.3 to 0.6. An earlier blend weighted embeddings at 45% from a 0.20 floor, which picked `SHPMT_ID` for a shipment's `order_id`, picked `DX_CD_SYS` for `ICD10_CODE`, and lifted `time_to_fill_days` (which has no source) over the abstain line.
- Some margins are still narrow: `ORD_NBR` beats `SHPMT_ID` 91 to 89, and `DX_CD` beats `DX_CD_SYS` 53 to 52. Re-check them if you change `Weights`.

`tests/test_embeddings.py` runs this comparison when `sentence-transformers` is installed.

The scoring weights were tuned on the retail sample, and the other three were written afterwards as a check. All are small and synthetic, so treat these results as a regression check, not a benchmark. Before relying on the confidence bands for a real program, [measure them on your own fields](../docs/adapt-to-your-domain.md#1-measure-it-on-your-own-fields-first).

## Regression guard

`tests/test_benchmarks.py` runs the benchmark in CI and fails if accuracy drops below the floors recorded here, for all tables and for the held-out half with and without the glossary. It also checks the committed split matches `balanced_split`.
