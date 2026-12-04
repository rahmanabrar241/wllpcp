# Load test results

- Target: `http://localhost:8000` (single API container / process, SQLite, CPU only)
- Mix: 60% `GET /queue` (prioritisation API), 20% `GET /dma/DMA-GUL-014`, 20% `GET /health`
- 8 s per concurrency level, closed-loop threads (each sends the next request on response)
- Queue results are cached per data version; any ingest/case change invalidates the cache and the next request recomputes all roles + fusion.

| concurrency | requests | req/s | p50 ms | p95 ms | p99 ms | /queue p95 ms | errors | error rate |
|---|---|---|---|---|---|---|---|---|
| 1 | 3699 | 462.4 | 1.7 | 4.2 | 4.8 | 2.2 | 0 | 0.00% |
| 10 | 4235 | 529.4 | 14.1 | 48.8 | 68.4 | 18.7 | 0 | 0.00% |
| 25 | 4373 | 546.6 | 33.2 | 130.5 | 170.9 | 41.0 | 0 | 0.00% |
| 50 | 4309 | 538.6 | 66.5 | 254.1 | 346.5 | 79.3 | 0 | 0.00% |
