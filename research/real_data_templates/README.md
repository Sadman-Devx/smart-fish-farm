# Real farm data templates

One folder per farm. UTF-8 CSV, dates as YYYY-MM-DD.

| file | columns | notes |
|---|---|---|
| batches.csv | batch_ref, pond, species, stocking_date, initial_count, initial_avg_weight_g, notes | species: tilapia / catfish / carp / other. `batch_ref` is your own label (e.g. A1) |
| growth.csv | batch_ref, date, avg_weight_g, surviving_count | sample-weighing; >= 2 per batch (stocking weight is already in batches.csv); gaps over 30 days are ignored by the ML evaluation |
| feed.csv | batch_ref, date, feed_kg | ONE row per batch per day (sum the day's feedings) |
| mortality.csv (optional) | batch_ref, date, count, cause | cause: disease / oxygen / temperature / predator / unknown / other |
| water.csv (optional) | pond, timestamp, water_temp_c, dissolved_oxygen_mg_l, ph | timestamp like 2026-03-01T08:00; needed for the feed-model comparison |

Minimum for an FCR number: batches + growth (2+ rows) + feed.
Minimum for the ML real-data evaluation: >= 10 growth-interval rows from >= 2 batches.
Record real measurements only. The importer rejects impossible values but cannot detect invented ones.
