"""GET / redirects to the API docs and stays out of the per-request log."""
import asyncio

from httpx import ASGITransport, AsyncClient

from app import main


async def _get(path):
    async with AsyncClient(transport=ASGITransport(app=main.app), base_url="http://test") as client:
        return await client.get(path)


def test_root_redirects_to_docs_without_request_log(monkeypatch):
    events = []
    monkeypatch.setattr(main, "log_event", lambda event, **f: events.append((event, f.get("path"))))
    r = asyncio.run(_get("/"))
    assert r.status_code in (302, 307) and r.headers["location"] == "/docs"
    assert ("http", "/") not in events
    asyncio.run(_get("/no-such-path"))  # control: ordinary requests are still logged
    assert ("http", "/no-such-path") in events
