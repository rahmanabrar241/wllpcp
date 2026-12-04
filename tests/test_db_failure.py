import asyncio
import sqlite3

from httpx import ASGITransport, AsyncClient

from app import db
from app.main import app


def test_simulated_db_failure_serves_snapshot_and_blocks_writes(monkeypatch):
    asyncio.run(check_simulated_db_failure(monkeypatch))


async def check_simulated_db_failure(monkeypatch):
    def unavailable(*args, **kwargs):
        raise sqlite3.OperationalError("test database is unavailable")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post("/admin/reset")).status_code == 200
        baseline = (await client.get("/queue")).json()
        assert baseline["items"]
        enabled = await client.post("/admin/simulate/db_failure", params={"enabled": True})
        assert enabled.json() == {"enabled": True}
        try:
            with monkeypatch.context() as blocked:
                blocked.setattr(db, "q", unavailable)
                blocked.setattr(db, "ex", unavailable)

                response = await client.get("/queue")
                assert response.status_code == 200
                snapshot = response.json()
                assert snapshot["stale_snapshot"] is True
                assert snapshot["mode"] == "read_only_snapshot"
                assert snapshot["items"] == baseline["items"]
                assert snapshot["computed_at"] == baseline["computed_at"]

                health = (await client.get("/health")).json()
                assert health["status"] == "degraded"
                assert health["db"] == "simulated_failure"

                writes = [
                    ("/ingest/dma_metrics", {"content": "test"}),
                    ("/cases/test-case/transition", {"json": {"to_status": "resolved", "actor": "tester"}}),
                    ("/cases", {"json": {"dma_id": baseline["items"][0]["dma_id"], "actor": "tester"}}),
                    ("/admin/reset", {}),
                ]
                for path, kwargs in writes:
                    response = await client.post(path, **kwargs)
                    assert response.status_code == 503
                    assert response.json() == {"detail": "read-only: database unavailable (simulated)"}
        finally:
            restored = await client.post("/admin/simulate/db_failure", params={"enabled": False})

        assert restored.json() == {"enabled": False}
        assert (await client.get("/health")).json()["status"] == "ok"
        assert (await client.get("/queue")).json()["stale_snapshot"] is False
