# IoT ingestion stress test

| Item | Value |
|---|---|
| Database | postgresql |
| Requests / threads / ponds | 300 / 8 / 10 |
| Abnormal readings | 30 % (each creates a new alert + e-mail) |
| SMTP | simulated, 300.0 ms sleep |
| Celery enqueue (async) | stubbed (publish cost not measured) |
| Seed | 42 |

| Mode | Requests | Errors | Throughput (req/s) | Mean (ms) | p50 | p95 | p99 | Max |
|---|---|---|---|---|---|---|---|---|
| sync | 300 | 0 | 37.8 | 177.4 | 64.2 | 487.5 | 613.6 | 726.7 |
| async | 300 | 0 | 71.2 | 96.1 | 93.0 | 137.1 | 163.7 | 211.5 |

- **sync**: abnormal requests 105, alerts in DB 207, e-mails 104
- **async**: abnormal requests 105, alerts in DB 20, e-mails 10, worker: 300/300 tasks ok in 5.9 s (not request latency)

## Limits

- In-process test client, not a network test; no web-server / proxy overhead.
- SMTP latency is an assumption unless `--real-email`; the sync-vs-async gap scales with it.
- Run on the production-like database; SQLite serialises writers and is not representative.
- Errors are non-201 responses or exceptions (e.g. lock timeouts); they are excluded from latency.
