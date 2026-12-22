import asyncio
import socket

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


@pytest.mark.parametrize("blocked", [True, False])
def test_wrong_tls_version_reports_dns_without_retry(monkeypatch, blocked):
    calls = []

    def lookup(host):
        assert host == "example.org"
        if blocked:
            return ("walledgarden.telekom.sk", [host], [])
        raise socket.gaierror()

    def fail(request):
        calls.append(request)
        raise httpx.ConnectError("[SSL: WRONG_VERSION_NUMBER]", request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fail)) as client:
            await Reader(client).get("https://example.org/")

    monkeypatch.setattr(socket, "gethostbyname_ex", lookup)
    with pytest.raises(httpx.ConnectError, match="example.org") as exc:
        asyncio.run(run())
    assert ("walledgarden.telekom.sk" in str(exc.value)) == blocked
    assert "WRONG_VERSION_NUMBER" in str(exc.value)
    assert len(calls) == 1 and exc.value.request == calls[0]
