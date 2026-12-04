import asyncio

from httpx import ASGITransport, AsyncClient

from app import cases, service
from app.main import app


def test_snapshot_blocks_new_cases_and_assignments_but_allows_progress(monkeypatch):
    def broken_compute(*args, **kwargs):
        raise RuntimeError("ranking unavailable")

    async def check():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.post("/admin/reset")).status_code == 200
            active = cases.create_case("DMA-GUL-014", "tester")["case_id"]
            waiting = cases.create_case("DMA-GUL-014", "tester")["case_id"]
            assignment = {"to_status": "assigned", "actor": "tester", "owner": "operator", "review_ack": True}
            assert (await client.post(f"/cases/{active}/transition", json=assignment)).status_code == 200
            snapshot = service.get_queue()
            with monkeypatch.context() as failure:
                failure.setattr(service, "compute_queue", broken_compute)
                service.bump()
                assert service.get_queue()["stale_snapshot"]
                responses = [
                    await client.post("/cases", json={"dma_id": "DMA-GUL-014", "actor": "tester"}),
                    await client.post(f"/cases/{waiting}/transition", json=assignment),
                ]
                for response in responses:
                    assert response.status_code == 409
                    assert response.json()["detail"] == (
                        f"Read-only snapshot (computed {snapshot['computed_at']}): live ranking unavailable; "
                        "new cases and assignments are blocked"
                    )
                for status in ("acknowledged", "in_progress", "resolved"):
                    result = await client.post(f"/cases/{active}/transition",
                                               json={"to_status": status, "actor": "tester"})
                    assert result.status_code == 200
                    assert result.json()["status"] == status
            assert (await client.post(f"/cases/{waiting}/transition", json=assignment)).status_code == 200

    asyncio.run(check())


def test_live_fallback_allows_assignment_after_review():
    async def check():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.post("/admin/reset")).status_code == 200
            case_id = cases.create_case("DMA-GUL-014", "tester")["case_id"]
            assert (await client.post("/admin/roles/fusion", params={"enabled": False})).status_code == 200
            try:
                queue = (await client.get("/queue")).json()
                assert queue["mode"] == "fallback"
                assert not queue["stale_snapshot"]
                response = await client.post(f"/cases/{case_id}/transition", json={
                    "to_status": "assigned", "actor": "tester", "owner": "operator", "review_ack": True,
                })
                assert response.status_code == 200
                assert response.json()["status"] == "assigned"
            finally:
                await client.post("/admin/roles/fusion", params={"enabled": True})

    asyncio.run(check())
