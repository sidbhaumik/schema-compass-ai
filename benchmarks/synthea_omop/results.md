# Benchmark results: synthea_omop (dev split)

| Measure | Name similarity (baseline) | Schema Compass | Schema Compass + documents | Schema Compass + embeddings | Schema Compass + embeddings + documents |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source table ranked first | 38% (3/8) | 62% (5/8) | 75% (6/8) | 75% (6/8) | 75% (6/8) |
| Source column ranked first | 12% (7/60) | 47% (28/60) | 68% (41/60) | 50% (30/60) | 72% (43/60) |
| ... and confident enough to recommend (40+) | 12% (7/60) | 20% (12/60) | 53% (32/60) | 18% (11/60) | 57% (34/60) |
| Right column in the top 3 | 18% (11/60) | 62% (37/60) | 78% (47/60) | 67% (40/60) | 78% (47/60) |
| Right column in the top 5 | 20% (12/60) | 63% (38/60) | 78% (47/60) | 70% (42/60) | 80% (48/60) |
| Mean reciprocal rank | 0.15 | 0.55 | 0.73 | 0.59 | 0.76 |
| Fields with no source left unmatched | 0% (0/60) | 80% (48/60) | 70% (42/60) | 83% (50/60) | 70% (42/60) |
| Fields with no source scored 60+ (confidently wrong) | 30% (18/60) | 7% (4/60) | 7% (4/60) | 7% (4/60) | 8% (5/60) |
| Correct decisions overall | 6% (7/120) | 50% (60/120) | 62% (74/120) | 51% (61/120) | 63% (76/120) |
| Calibration error (lower is better) | 52.7 pts | 3.0 pts | 3.2 pts | 2.7 pts | 2.3 pts |
| Time per lookup | 2 ms | 4 ms | 4 ms | 6 ms | 4 ms |

## Name similarity (baseline)

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 4% (1/24) | 17% (4/24) |
| transformed | 26% (6/23) | 30% (7/23) |
| vocabulary lookup | 0% (0/13) | 0% (0/13) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 40-60 | 82 | 50% | 7% |
| 60-80 | 34 | 67% | 3% |
| 80-100 | 10 | 94% | 0% |

## Schema Compass

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 46% (11/24) | 62% (15/24) |
| transformed | 44% (10/23) | 61% (14/23) |
| vocabulary lookup | 54% (7/13) | 62% (8/13) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 100 | 16% | 16% |
| 40-60 | 17 | 50% | 47% |
| 60-80 | 6 | 71% | 50% |
| 80-100 | 3 | 93% | 33% |

## Schema Compass + documents

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 58% (14/24) | 71% (17/24) |
| transformed | 74% (17/23) | 87% (20/23) |
| vocabulary lookup | 77% (10/13) | 77% (10/13) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 70 | 12% | 13% |
| 40-60 | 39 | 53% | 51% |
| 60-80 | 6 | 76% | 67% |
| 80-100 | 11 | 92% | 73% |

## Schema Compass + embeddings

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 46% (11/24) | 62% (15/24) |
| transformed | 52% (12/23) | 74% (17/23) |
| vocabulary lookup | 54% (7/13) | 62% (8/13) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 104 | 18% | 18% |
| 40-60 | 13 | 50% | 54% |
| 60-80 | 7 | 67% | 43% |
| 80-100 | 2 | 93% | 50% |

## Schema Compass + embeddings + documents

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 58% (14/24) | 71% (17/24) |
| transformed | 83% (19/23) | 87% (20/23) |
| vocabulary lookup | 77% (10/13) | 77% (10/13) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 68 | 13% | 13% |
| 40-60 | 36 | 51% | 53% |
| 60-80 | 13 | 70% | 62% |
| 80-100 | 9 | 90% | 78% |

# Benchmark results: synthea_omop (test split)

| Measure | Name similarity (baseline) | Schema Compass | Schema Compass + documents | Schema Compass + embeddings | Schema Compass + embeddings + documents |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source table ranked first | 38% (3/8) | 62% (5/8) | 62% (5/8) | 62% (5/8) | 75% (6/8) |
| Source column ranked first | 2% (1/52) | 31% (16/52) | 60% (31/52) | 33% (17/52) | 73% (38/52) |
| ... and confident enough to recommend (40+) | 2% (1/52) | 14% (7/52) | 56% (29/52) | 14% (7/52) | 52% (27/52) |
| Right column in the top 3 | 2% (1/52) | 56% (29/52) | 65% (34/52) | 60% (31/52) | 79% (41/52) |
| Right column in the top 5 | 2% (1/52) | 62% (32/52) | 65% (34/52) | 64% (33/52) | 85% (44/52) |
| Mean reciprocal rank | 0.03 | 0.44 | 0.66 | 0.46 | 0.78 |
| Fields with no source left unmatched | 4% (2/44) | 96% (42/44) | 66% (29/44) | 96% (42/44) | 68% (30/44) |
| Fields with no source scored 60+ (confidently wrong) | 20% (9/44) | 2% (1/44) | 7% (3/44) | 2% (1/44) | 7% (3/44) |
| Correct decisions overall | 3% (3/96) | 51% (49/96) | 60% (58/96) | 51% (49/96) | 59% (57/96) |
| Calibration error (lower is better) | 57.1 pts | 10.5 pts | 8.4 pts | 10.1 pts | 7.0 pts |
| Time per lookup | 2 ms | 4 ms | 4 ms | 7 ms | 4 ms |

## Name similarity (baseline)

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 4% (1/24) | 4% (1/24) |
| transformed | 0% (0/20) | 0% (0/20) |
| vocabulary lookup | 0% (0/8) | 0% (0/8) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 2 | 37% | 0% |
| 40-60 | 60 | 51% | 2% |
| 60-80 | 36 | 68% | 0% |
| 80-100 | 3 | 95% | 0% |

## Schema Compass

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 38% (9/24) | 71% (17/24) |
| transformed | 10% (2/20) | 35% (7/20) |
| vocabulary lookup | 62% (5/8) | 62% (5/8) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 89 | 18% | 10% |
| 40-60 | 5 | 49% | 60% |
| 60-80 | 2 | 78% | 100% |
| 80-100 | 5 | 94% | 40% |

## Schema Compass + documents

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 71% (17/24) | 79% (19/24) |
| transformed | 45% (9/20) | 50% (10/20) |
| vocabulary lookup | 62% (5/8) | 62% (5/8) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 51 | 14% | 4% |
| 40-60 | 31 | 53% | 48% |
| 60-80 | 5 | 73% | 60% |
| 80-100 | 14 | 89% | 79% |

## Schema Compass + embeddings

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 42% (10/24) | 71% (17/24) |
| transformed | 10% (2/20) | 45% (9/20) |
| vocabulary lookup | 62% (5/8) | 62% (5/8) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 89 | 18% | 11% |
| 40-60 | 5 | 45% | 60% |
| 60-80 | 2 | 72% | 100% |
| 80-100 | 5 | 88% | 40% |

## Schema Compass + embeddings + documents

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 79% (19/24) | 83% (20/24) |
| transformed | 70% (14/20) | 80% (16/20) |
| vocabulary lookup | 62% (5/8) | 62% (5/8) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 54 | 14% | 20% |
| 40-60 | 28 | 51% | 46% |
| 60-80 | 10 | 73% | 80% |
| 80-100 | 9 | 86% | 67% |

# Benchmark results: synthea_omop

| Measure | Name similarity (baseline) | Schema Compass | Schema Compass + documents | Schema Compass + embeddings | Schema Compass + embeddings + documents |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source table ranked first | 38% (6/16) | 62% (10/16) | 69% (11/16) | 69% (11/16) | 75% (12/16) |
| Source column ranked first | 7% (8/112) | 39% (44/112) | 64% (72/112) | 42% (47/112) | 72% (81/112) |
| ... and confident enough to recommend (40+) | 7% (8/112) | 17% (19/112) | 55% (61/112) | 16% (18/112) | 55% (61/112) |
| Right column in the top 3 | 11% (12/112) | 59% (66/112) | 72% (81/112) | 63% (71/112) | 79% (88/112) |
| Right column in the top 5 | 12% (13/112) | 62% (70/112) | 72% (81/112) | 67% (75/112) | 82% (92/112) |
| Mean reciprocal rank | 0.09 | 0.50 | 0.70 | 0.53 | 0.77 |
| Fields with no source left unmatched | 2% (2/104) | 86% (90/104) | 68% (71/104) | 88% (92/104) | 69% (72/104) |
| Fields with no source scored 60+ (confidently wrong) | 26% (27/104) | 5% (5/104) | 7% (7/104) | 5% (5/104) | 8% (8/104) |
| Correct decisions overall | 5% (10/216) | 50% (109/216) | 61% (132/216) | 51% (110/216) | 62% (133/216) |
| Calibration error (lower is better) | 54.6 pts | 5.3 pts | 5.1 pts | 5.2 pts | 3.1 pts |
| Time per lookup | 2 ms | 4 ms | 4 ms | 4 ms | 4 ms |

## Name similarity (baseline)

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 4% (2/48) | 10% (5/48) |
| transformed | 14% (6/43) | 16% (7/43) |
| vocabulary lookup | 0% (0/21) | 0% (0/21) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 2 | 37% | 0% |
| 40-60 | 142 | 50% | 5% |
| 60-80 | 70 | 68% | 1% |
| 80-100 | 13 | 95% | 0% |

## Schema Compass

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 42% (20/48) | 67% (32/48) |
| transformed | 28% (12/43) | 49% (21/43) |
| vocabulary lookup | 57% (12/21) | 62% (13/21) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 189 | 17% | 13% |
| 40-60 | 22 | 50% | 50% |
| 60-80 | 8 | 73% | 62% |
| 80-100 | 8 | 94% | 38% |

## Schema Compass + documents

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 65% (31/48) | 75% (36/48) |
| transformed | 60% (26/43) | 70% (30/43) |
| vocabulary lookup | 71% (15/21) | 71% (15/21) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 121 | 13% | 9% |
| 40-60 | 70 | 53% | 50% |
| 60-80 | 11 | 74% | 64% |
| 80-100 | 25 | 90% | 76% |

## Schema Compass + embeddings

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 44% (21/48) | 67% (32/48) |
| transformed | 33% (14/43) | 60% (26/43) |
| vocabulary lookup | 57% (12/21) | 62% (13/21) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 193 | 18% | 15% |
| 40-60 | 18 | 48% | 56% |
| 60-80 | 9 | 68% | 56% |
| 80-100 | 7 | 89% | 43% |

## Schema Compass + embeddings + documents

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 69% (33/48) | 77% (37/48) |
| transformed | 77% (33/43) | 84% (36/43) |
| vocabulary lookup | 71% (15/21) | 71% (15/21) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 122 | 14% | 16% |
| 40-60 | 64 | 51% | 50% |
| 60-80 | 23 | 71% | 70% |
| 80-100 | 18 | 88% | 72% |
