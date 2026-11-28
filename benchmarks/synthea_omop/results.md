# Benchmark results: synthea_omop (dev split)

| Measure | Name similarity (baseline) | Schema Compass | Schema Compass + documents | Schema Compass + embeddings | Schema Compass + embeddings + documents |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source table ranked first | 38% (3/8) | 62% (5/8) | 75% (6/8) | 75% (6/8) | 75% (6/8) |
| Source column ranked first | 12% (7/60) | 47% (28/60) | 68% (41/60) | 50% (30/60) | 72% (43/60) |
| ... and confident enough to recommend (40+) | 12% (7/60) | 15% (9/60) | 33% (20/60) | 12% (7/60) | 25% (15/60) |
| Right column in the top 3 | 18% (11/60) | 62% (37/60) | 78% (47/60) | 67% (40/60) | 78% (47/60) |
| Right column in the top 5 | 20% (12/60) | 63% (38/60) | 78% (47/60) | 70% (42/60) | 80% (48/60) |
| Mean reciprocal rank | 0.15 | 0.55 | 0.73 | 0.59 | 0.76 |
| Fields with no source left unmatched | 0% (0/60) | 83% (50/60) | 83% (50/60) | 92% (55/60) | 88% (53/60) |
| Fields with no source scored 60+ (confidently wrong) | 30% (18/60) | 3% (2/60) | 3% (2/60) | 3% (2/60) | 3% (2/60) |
| Correct decisions overall | 6% (7/120) | 49% (59/120) | 58% (70/120) | 52% (62/120) | 57% (68/120) |
| Calibration error (lower is better) | 47.3 pts | 24.5 pts | 29.7 pts | 29.0 pts | 37.7 pts |
| Time per lookup | 2 ms | 4 ms | 4 ms | 6 ms | 4 ms |

## Name similarity (baseline)

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 4% (1/24) | 17% (4/24) |
| transformed | 26% (6/23) | 30% (7/23) |
| vocabulary lookup | 0% (0/13) | 0% (0/13) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 40-60 | 39 | 51% | 15% |
| 60-80 | 17 | 68% | 6% |
| 80-100 | 4 | 99% | 0% |

## Schema Compass

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 46% (11/24) | 62% (15/24) |
| transformed | 44% (10/23) | 61% (14/23) |
| vocabulary lookup | 54% (7/13) | 62% (8/13) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 50 | 17% | 38% |
| 40-60 | 7 | 47% | 100% |
| 60-80 | 2 | 65% | 50% |
| 80-100 | 1 | 91% | 100% |

## Schema Compass + documents

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 58% (14/24) | 71% (17/24) |
| transformed | 74% (17/23) | 87% (20/23) |
| vocabulary lookup | 77% (10/13) | 77% (10/13) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 37 | 26% | 57% |
| 40-60 | 13 | 46% | 85% |
| 60-80 | 5 | 67% | 80% |
| 80-100 | 5 | 84% | 100% |

## Schema Compass + embeddings

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 46% (11/24) | 62% (15/24) |
| transformed | 52% (12/23) | 74% (17/23) |
| vocabulary lookup | 54% (7/13) | 62% (8/13) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 52 | 16% | 44% |
| 40-60 | 6 | 46% | 83% |
| 60-80 | 2 | 70% | 100% |

## Schema Compass + embeddings + documents

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 58% (14/24) | 71% (17/24) |
| transformed | 83% (19/23) | 87% (20/23) |
| vocabulary lookup | 77% (10/13) | 77% (10/13) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 43 | 24% | 65% |
| 40-60 | 10 | 47% | 80% |
| 60-80 | 6 | 72% | 100% |
| 80-100 | 1 | 82% | 100% |

# Benchmark results: synthea_omop (test split)

| Measure | Name similarity (baseline) | Schema Compass | Schema Compass + documents | Schema Compass + embeddings | Schema Compass + embeddings + documents |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source table ranked first | 38% (3/8) | 62% (5/8) | 88% (7/8) | 62% (5/8) | 88% (7/8) |
| Source column ranked first | 2% (1/52) | 31% (16/52) | 83% (43/52) | 33% (17/52) | 85% (44/52) |
| ... and confident enough to recommend (40+) | 2% (1/52) | 8% (4/52) | 48% (25/52) | 8% (4/52) | 42% (22/52) |
| Right column in the top 3 | 2% (1/52) | 56% (29/52) | 86% (45/52) | 60% (31/52) | 86% (45/52) |
| Right column in the top 5 | 2% (1/52) | 62% (32/52) | 86% (45/52) | 64% (33/52) | 86% (45/52) |
| Mean reciprocal rank | 0.03 | 0.44 | 0.85 | 0.46 | 0.86 |
| Fields with no source left unmatched | 4% (2/44) | 98% (43/44) | 73% (32/44) | 98% (43/44) | 93% (41/44) |
| Fields with no source scored 60+ (confidently wrong) | 20% (9/44) | 2% (1/44) | 2% (1/44) | 2% (1/44) | 2% (1/44) |
| Correct decisions overall | 3% (3/96) | 49% (47/96) | 59% (57/96) | 49% (47/96) | 66% (63/96) |
| Calibration error (lower is better) | 59.2 pts | 7.6 pts | 39.7 pts | 13.6 pts | 44.8 pts |
| Time per lookup | 2 ms | 4 ms | 4 ms | 6 ms | 4 ms |

## Name similarity (baseline)

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 4% (1/24) | 4% (1/24) |
| transformed | 0% (0/20) | 0% (0/20) |
| vocabulary lookup | 0% (0/8) | 0% (0/8) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 40-60 | 24 | 52% | 4% |
| 60-80 | 27 | 68% | 0% |
| 80-100 | 1 | 86% | 0% |

## Schema Compass

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 38% (9/24) | 71% (17/24) |
| transformed | 10% (2/20) | 35% (7/20) |
| vocabulary lookup | 62% (5/8) | 62% (5/8) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 46 | 19% | 26% |
| 60-80 | 4 | 74% | 75% |
| 80-100 | 2 | 88% | 50% |

## Schema Compass + documents

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 88% (21/24) | 92% (22/24) |
| transformed | 75% (15/20) | 80% (16/20) |
| vocabulary lookup | 88% (7/8) | 88% (7/8) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 23 | 34% | 78% |
| 40-60 | 15 | 50% | 87% |
| 60-80 | 10 | 68% | 100% |
| 80-100 | 4 | 91% | 50% |

## Schema Compass + embeddings

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 42% (10/24) | 71% (17/24) |
| transformed | 10% (2/20) | 45% (9/20) |
| vocabulary lookup | 62% (5/8) | 62% (5/8) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 46 | 17% | 28% |
| 40-60 | 2 | 58% | 100% |
| 60-80 | 4 | 72% | 50% |

## Schema Compass + embeddings + documents

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 88% (21/24) | 92% (22/24) |
| transformed | 80% (16/20) | 80% (16/20) |
| vocabulary lookup | 88% (7/8) | 88% (7/8) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 28 | 29% | 79% |
| 40-60 | 18 | 49% | 100% |
| 60-80 | 6 | 72% | 67% |

# Benchmark results: synthea_omop

| Measure | Name similarity (baseline) | Schema Compass | Schema Compass + documents | Schema Compass + embeddings | Schema Compass + embeddings + documents |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source table ranked first | 38% (6/16) | 62% (10/16) | 81% (13/16) | 69% (11/16) | 81% (13/16) |
| Source column ranked first | 7% (8/112) | 39% (44/112) | 75% (84/112) | 42% (47/112) | 78% (87/112) |
| ... and confident enough to recommend (40+) | 7% (8/112) | 12% (13/112) | 40% (45/112) | 10% (11/112) | 33% (37/112) |
| Right column in the top 3 | 11% (12/112) | 59% (66/112) | 82% (92/112) | 63% (71/112) | 82% (92/112) |
| Right column in the top 5 | 12% (13/112) | 62% (70/112) | 82% (92/112) | 67% (75/112) | 83% (93/112) |
| Mean reciprocal rank | 0.09 | 0.50 | 0.79 | 0.53 | 0.81 |
| Fields with no source left unmatched | 2% (2/104) | 89% (93/104) | 79% (82/104) | 94% (98/104) | 90% (94/104) |
| Fields with no source scored 60+ (confidently wrong) | 26% (27/104) | 3% (3/104) | 3% (3/104) | 3% (3/104) | 3% (3/104) |
| Correct decisions overall | 5% (10/216) | 49% (106/216) | 59% (127/216) | 50% (109/216) | 61% (131/216) |
| Calibration error (lower is better) | 52.9 pts | 16.4 pts | 33.0 pts | 20.8 pts | 40.4 pts |
| Time per lookup | 2 ms | 4 ms | 4 ms | 4 ms | 4 ms |

## Name similarity (baseline)

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 4% (2/48) | 10% (5/48) |
| transformed | 14% (6/43) | 16% (7/43) |
| vocabulary lookup | 0% (0/21) | 0% (0/21) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 40-60 | 63 | 51% | 11% |
| 60-80 | 44 | 68% | 2% |
| 80-100 | 5 | 96% | 0% |

## Schema Compass

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 42% (20/48) | 67% (32/48) |
| transformed | 28% (12/43) | 49% (21/43) |
| vocabulary lookup | 57% (12/21) | 62% (13/21) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 96 | 18% | 32% |
| 40-60 | 7 | 47% | 100% |
| 60-80 | 6 | 71% | 67% |
| 80-100 | 3 | 89% | 67% |

## Schema Compass + documents

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 73% (35/48) | 81% (39/48) |
| transformed | 74% (32/43) | 84% (36/43) |
| vocabulary lookup | 81% (17/21) | 81% (17/21) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 60 | 29% | 65% |
| 40-60 | 28 | 48% | 86% |
| 60-80 | 15 | 68% | 93% |
| 80-100 | 9 | 87% | 78% |

## Schema Compass + embeddings

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 44% (21/48) | 67% (32/48) |
| transformed | 33% (14/43) | 60% (26/43) |
| vocabulary lookup | 57% (12/21) | 62% (13/21) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 98 | 16% | 37% |
| 40-60 | 8 | 49% | 88% |
| 60-80 | 6 | 71% | 67% |

## Schema Compass + embeddings + documents

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 73% (35/48) | 81% (39/48) |
| transformed | 81% (35/43) | 84% (36/43) |
| vocabulary lookup | 81% (17/21) | 81% (17/21) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 71 | 26% | 70% |
| 40-60 | 28 | 48% | 93% |
| 60-80 | 12 | 72% | 83% |
| 80-100 | 1 | 82% | 100% |
