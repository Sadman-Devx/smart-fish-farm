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
| async | 300 | 0 | 134.5 | 48.5 | 45.1 | 76.5 | 138.8 | 163.2 |
| sync | 300 | 0 | 57.0 | 130.7 | 23.7 | 370.2 | 416.5 | 431.5 |

- **async**: abnormal requests 105, alerts in DB 20, e-mails 10, worker: 300/300 tasks ok in 4.6 s (not request latency)
- **sync**: abnormal requests 105, alerts in DB 209, e-mails 105

## Limits

- In-process test client, not a network test; no web-server / proxy overhead.
- SMTP latency is an assumption unless `--real-email`; the sync-vs-async gap scales with it.
- Run on the production-like database; SQLite serialises writers and is not representative.
- Errors are non-201 responses or exceptions (e.g. lock timeouts); they are excluded from latency.
