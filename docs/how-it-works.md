# How matching works

For each target field, Schema Compass reads its definition, searches the source metadata, weighs evidence from your documents and past decisions, and turns the result into a decision card. Everything runs on metadata (names, descriptions, types); actual data rows are never read.

```mermaid
flowchart LR
    T[Target field<br/>name · business name · description · type · length] --> R
    S[Source metadata] --> R[Search<br/>keywords · meaning · optional embeddings]
    G[Project glossary] --> R
    R --> SL[Shortlist<br/>best tables' columns + best global matches]
    K[Team knowledge<br/>S2T sheets · Slack · notes] --> E[Evidence]
    F[Reviewer decisions] --> E
    SL --> SC[Score<br/>similarity · table fit · type · role · width]
    E --> SC
    SC --> AI{AI review?}
    AI -- optional --> C[Claude verdicts<br/>rationale · load rule]
    AI --> D[Decision card<br/>confidence · why · checks]
    C --> D
    D -- approve / reject --> F
```

## Signals

| Signal | What it captures |
| --- | --- |
| Name similarity | Physical and business names after expanding abbreviations (`CUST_NM` becomes customer name), folding plurals, adding business synonyms and applying the project glossary. Generic source names such as `ID` or `CODE`, when shared by several tables, are read with their table (`patients id`). Character and word TF-IDF. |
| Description similarity | Word TF-IDF over names plus descriptions. |
| Semantic similarity *(optional)* | Sentence-transformer embeddings of business names and descriptions, with a 20% share. Cosines at or below 0.30 count as no signal, because related-but-wrong fields from the same domain often score 0.3–0.6. |
| Table fit | A column inherits its parent table's match strength. Tables are scored on how well their columns cover the target's columns. Columns from tables that score well below the best-matched table are scaled down, so a look-alike name elsewhere doesn't beat the matched table's own columns. They're also flagged as needing a join. |
| Data type and width | Same type, castable with a note (such as "decimal to integer may truncate"), or incompatible (score capped). A source text column wider than the target is flagged. |
| Field role | Identifier, name, amount, date, flag and so on, so `product_name` doesn't map to `SKU_ID`. |
| Evidence | S2T rows (strong), endorsements and warnings in Slack and notes, and "no source exists" statements. |
| Reviewer decisions | Approved pairs are pinned near 100; rejected pairs are suppressed. |

The weights live in `Weights` in [`engine.py`](../schema_compass/engine.py).

## How documents become evidence

A passage counts as evidence for a candidate only when it names both the target field and the source field.

- **Each sentence is read separately.** "Use X" counts only in a sentence that names the target.
- **Warnings.** "Not X" or "instead of X" in such a sentence warns against X. "X is deprecated" or "don't use X" warns wherever it appears.
- **Cautions.** Notes like "heads up", time zones or unit conversions become **checks before use** rather than votes for or against.
- **No source.** Phrases like "nothing to backfill", "no source" or "never stored" mark a target as having no source. If the passage names specific columns, this covers only those columns.
- **Glossaries** don't produce evidence. They change how names and descriptions are read, for that project only.

## Confidence and decisions

| Score | Decision |
| --- | --- |
| 80+ and a clear lead | **Use this source**: confirm quickly and use |
| 60–79 | **Likely source, confirm before using** |
| 40–59 | **Possible source, needs research** |
| Under 40 | **No reliable source found**: probably a new, derived or out-of-scope field |

On the [independent benchmark](../benchmarks/README.md), scores are cautious, especially with a glossary: many correct answers score under 40. Until confidence is recalibrated, look at the ranked candidates, not just the decision label.

## Scale

Source metadata is indexed once per project, so a single server handles tens of thousands of columns, and a full 2,000-term glossary adds almost no time. For much larger catalogs, move the vectors to Databricks Vector Search or Snowflake Cortex Search and keep this scoring layer as the reranker.
