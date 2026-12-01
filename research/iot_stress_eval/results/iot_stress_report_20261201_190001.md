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
| sync | 300 | 0 | 55.4 | 130.0 | 23.5 | 352.5 | 382.8 | 450.2 |
| async | 300 | 0 | 163.3 | 40.7 | 38.9 | 58.7 | 83.3 | 93.9 |

- **sync**: abnormal requests 105, alerts in DB 209, e-mails 105
- **async**: abnormal requests 105, alerts in DB 20, e-mails 10, worker: 300/300 tasks ok in 4.8 s (not request latency)

## Limits

- In-process test client, not a network test; no web-server / proxy overhead.
- SMTP latency is an assumption unless `--real-email`; the sync-vs-async gap scales with it.
- Run on the production-like database; SQLite serialises writers and is not representative.
- Errors are non-201 responses or exceptions (e.g. lock timeouts); they are excluded from latency.
