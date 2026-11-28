# Benchmark results: synthea_omop

| Measure | Name similarity (baseline) | Schema Compass | Schema Compass + embeddings |
| --- | ---: | ---: | ---: |
| Source table ranked first | 38% (6/16) | 62% (10/16) | 62% (10/16) |
| Source column ranked first | 7% (8/112) | 20% (22/112) | 20% (23/112) |
| ... and confident enough to recommend (40+) | 7% (8/112) | 12% (13/112) | 7% (8/112) |
| Right column in the top 3 | 11% (12/112) | 26% (29/112) | 31% (35/112) |
| Right column in the top 5 | 12% (13/112) | 34% (38/112) | 40% (45/112) |
| Mean reciprocal rank | 0.09 | 0.26 | 0.29 |
| Fields with no source left unmatched | 2% (2/104) | 86% (90/104) | 91% (95/104) |
| Fields with no source scored 60+ (confidently wrong) | 26% (27/104) | 3% (3/104) | 2% (2/104) |
| Correct decisions overall | 5% (10/216) | 48% (103/216) | 48% (103/216) |
| Calibration error (lower is better) | 52.9 pts | 10.4 pts | 7.7 pts |
| Time per lookup | 2 ms | 4 ms | 7 ms |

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
| direct | 27% (13/48) | 40% (19/48) |
| transformed | 12% (5/43) | 14% (6/43) |
| vocabulary lookup | 19% (4/21) | 19% (4/21) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 87 | 22% | 10% |
| 40-60 | 19 | 45% | 42% |
| 60-80 | 6 | 70% | 83% |

## Schema Compass + embeddings

| Mapping type | Ranked first | In top 3 |
| --- | ---: | ---: |
| direct | 27% (13/48) | 44% (21/48) |
| transformed | 14% (6/43) | 23% (10/43) |
| vocabulary lookup | 19% (4/21) | 19% (4/21) |

| Confidence band | Fields | Average confidence | Actually correct |
| --- | ---: | ---: | ---: |
| 0-40 | 100 | 22% | 15% |
| 40-60 | 9 | 48% | 56% |
| 60-80 | 3 | 67% | 100% |
