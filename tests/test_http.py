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


def test_corrupt_capture_is_preserved_without_logging_success(tmp_path):
    async def run():
        transport = httpx.MockTransport(lambda r: httpx.Response(200, content=b"original"))
        async with httpx.AsyncClient(transport=transport) as client:
            reader = Reader(client, tmp_path)
            result = await reader.get("https://example.org/")
            path = tmp_path / result.source.sha256
            path.write_bytes(b"tampered")
            with pytest.raises(ValueError, match="Digest mismatch"):
                await reader.get("https://example.org/")
            assert path.read_bytes() == b"tampered"
            assert len((tmp_path / "sources.jsonl").read_text(encoding="utf-8").splitlines()) == 1

    asyncio.run(run())
