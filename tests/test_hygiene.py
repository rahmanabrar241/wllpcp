import asyncio

from httpx import ASGITransport, AsyncClient

from app.logs import redact
from app.main import app


async def _post(path, **kwargs):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.post(path, **kwargs)


def test_unknown_ingest_kind_is_rejected():
    response = asyncio.run(_post("/ingest/unknown_kind", content=b"dma_id\nDMA-GUL-014\n"))
    assert response.status_code == 400
    assert response.json()["detail"] == "unknown kind unknown_kind"


def test_oversized_ingest_is_rejected():
    response = asyncio.run(_post("/ingest/dma_metrics", content=b"x" * 5_000_001))
    assert response.status_code == 413
    assert response.json()["detail"] == "payload too large"


def test_log_redaction_removes_phone_number():
    assert redact("Caller: 01712345678") == "Caller: [REDACTED_PHONE]"


def test_case_creation_rejects_malformed_dma_id():
    response = asyncio.run(_post("/cases", json={"dma_id": "bad-dma", "actor": "tester"}))
    assert response.status_code == 422
    assert any(error["loc"] == ["body", "dma_id"] for error in response.json()["detail"])
