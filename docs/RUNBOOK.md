# NeuraHack 2026 demo runbook

Run commands from the repository root. Start Docker Desktop in Linux-container mode, and keep ports 8000 and 8501 free.

| Service | Local address |
| --- | --- |
| Streamlit UI | http://localhost:8501 |
| API health | http://localhost:8000/health |
| API metrics | http://localhost:8000/metrics |
| Grafana, optional | http://localhost:3000/d/water-api/water-utility-api |
| Prometheus, optional | http://localhost:9090 |

## Docker

- **Start** with `docker compose up --build`. For a background launch use `docker compose up --build -d`.
- **Stop** with Ctrl+C in the foreground terminal, or run `docker compose stop` from a second terminal.
- **Restart** with `docker compose restart`. After a source update, use `docker compose up --build -d` to rebuild the images.
- **Add the monitoring services** with `docker compose --profile observability up --build -d`. Use `docker compose --profile observability stop` to stop all four services.
- **Confirm** that `curl.exe -fsS http://localhost:8000/health` returns `"status":"ok"` and the UI shows eight DMAs in the priority queue.

## Windows fallback

Use Python 3.10 or newer on `PATH`. Stop the Docker services first so the same ports are free. From PowerShell:

```powershell
.\run.bat
```

The batch file creates or reuses a virtual environment, installs dependencies, resets the demo baseline and starts both services. Keep its terminal open. Press Ctrl+C to stop the launcher, then check that ports 8000 and 8501 are free before running `.\run.bat` again. If either process remains, identify its PID with `Get-NetTCPConnection -LocalPort 8000,8501 -State Listen` and stop only that launcher process.

## Reset the demo baseline

Only reset when you are ready to discard the current demo cases, audit history and scenario changes. In **Ingest & scenarios**, press **Reset baseline**, or run:

```powershell
curl.exe -fsS -X POST http://localhost:8000/admin/reset
```

Recheck API health and the eight-DMA queue. Restore the DB in **Ops & resilience** first if the simulated failure is active.

## If the API dies during the demo

1. Keep the current Streamlit session open. If it has already loaded a queue, it shows the last known queue with a read-only warning. Pause operator writes and dispatch decisions while the queue is stale.
2. Inspect `docker compose ps` and `docker compose logs --tail 100 api`. Restart the API with `docker compose restart api`. If Compose reports the API is missing, use `docker compose up -d api`.
3. Wait for `/health` to return `"status":"ok"`, then reload the UI and confirm the live queue. Switch to the backup laptop if the primary cannot recover in time.

For the planned outage demo, load the queue first, then use **Simulate DB failure** under **Ops & resilience**. Show the stale snapshot and `db: simulated_failure` in Health. Ingest and case writes return HTTP 503 during the simulation. Use **Restore DB** to resume live operation. The setting is in memory and clears on API restart.

## Logs and metrics

- API JSON logs are in `runtime/logs/app.jsonl`. Follow service output with `docker compose logs -f api ui`.
- The API exports Prometheus metrics at `http://localhost:8000/metrics`. Grafana uses those metrics when the optional profile is running.

## Backup laptop

On the teammate's Windows laptop, install Git and Docker Desktop ahead of time, start Docker, and sign in to GitHub with an account that can clone the repo. Run:

```powershell
git clone --branch main https://github.com/rahmanabrar241/wllpcp.git
cd wllpcp
docker compose up --build
```

In a second PowerShell window, check health and open the UI:

```powershell
curl.exe -fsS http://localhost:8000/health
Start-Process 'http://localhost:8501'
```

Confirm `"status":"ok"` and all eight DMAs. Keep the backup stack running with its own local baseline. To switch laptops, open the backup UI and replay the required demo scenario there.

After Ahnaf's final merge, stop the foreground launcher with Ctrl+C and run this from the backup clone. Repeat both health and UI checks:

```powershell
git pull --ff-only origin main
docker compose up --build
```

If Docker is unavailable, free ports 8000 and 8501, ensure Python 3.10 or newer is on `PATH`, and launch from the backup clone:

```powershell
.\run.bat
```

Repeat the same health and UI checks.
