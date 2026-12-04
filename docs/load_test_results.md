# Load test results

- Target: `http://localhost:8000` (single API container / process, SQLite, CPU only)
- Mix: 60% `GET /queue` (prioritisation API), 20% `GET /dma/DMA-GUL-014`, 20% `GET /health`
- 20 s per concurrency level, closed-loop threads (each sends the next request on response)
- Queue results are cached per data version; any ingest/case change invalidates the cache and the next request recomputes all roles + fusion.

| concurrency | requests | req/s | p50 ms | p95 ms | p99 ms | /queue p95 ms | errors | error rate |
|---|---|---|---|---|---|---|---|---|
| 1 | 2512 | 125.6 | 6.4 | 15.6 | 21.7 | 8.3 | 0 | 0.00% |
| 10 | 3623 | 181.2 | 13.7 | 182.6 | 243.5 | 19.5 | 0 | 0.00% |
| 25 | 3955 | 197.8 | 14.8 | 470.5 | 643.4 | 22.4 | 0 | 0.00% |
| 50 | 3689 | 184.4 | 80.2 | 863.8 | 1202.5 | 99.7 | 0 | 0.00% |
