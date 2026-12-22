import asyncio

import httpx
import pytest

from connectors.http import Reader


def test_retries_then_archives(tmp_path):
    responses = iter(
        [httpx.Response(429, headers={"Retry-After": "0"}), httpx.Response(200, json=[])]
    )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: next(responses))) as c:
            return await Reader(c, tmp_path).get("https://example.org/a", {"cursor": "a+ b"})

    result = asyncio.run(run())
    assert result.json(list) == []
    assert (tmp_path / result.source.sha256).read_bytes() == result.body
    assert "cursor=a%2B+b" in result.source.url
    with pytest.raises(TypeError):
        result.json()


@pytest.mark.parametrize("code", [302, 404, 429])
def test_no_redirect_or_retry_past_budget(code):
    calls = []

    def serve(r):
        calls.append(r)
        return httpx.Response(code, headers={"Retry-After": "3600", "Location": "/other"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as c:
            await Reader(c).get("https://example.org/")

    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(run())
    assert len(calls) == 1
