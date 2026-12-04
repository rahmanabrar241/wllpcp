# Load test results

- Target: `http://localhost:8000` (single API container / process, SQLite, CPU only)
- Mix: 60% `GET /queue` (prioritisation API), 20% `GET /dma/DMA-GUL-014`, 20% `GET /health`
- 20 s per concurrency level, closed-loop threads (each sends the next request on response)
- Queue results are cached per data version; any ingest/case change invalidates the cache and the next request recomputes all roles + fusion.

| concurrency | requests | req/s | p50 ms | p95 ms | p99 ms | /queue p95 ms | errors | error rate |
|---|---|---|---|---|---|---|---|---|
| 1 | 3178 | 158.9 | 5.6 | 10.1 | 15.7 | 7.7 | 0 | 0.00% |
| 10 | 5734 | 286.7 | 15.4 | 123.6 | 170.4 | 22.9 | 0 | 0.00% |
| 25 | 5830 | 291.5 | 19.1 | 358.2 | 512.5 | 29.7 | 0 | 0.00% |
| 50 | 5857 | 292.9 | 51.6 | 641.3 | 923.0 | 65.8 | 0 | 0.00% |
