"""Bounded public GET requests. The caller owns the pooled HTTP client."""

import asyncio
import hashlib
import json
import socket
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Protocol

import httpx

from storage.archive import save_capture

from .models import Source


@dataclass(frozen=True)
class Response:
    source: Source
    body: bytes

    def json(self, expected: type = dict):
        data = json.loads(self.body)
        if not isinstance(data, expected):
            raise TypeError(f"Expected {expected.__name__} from {self.source.url}")
        return data


class MissingCapture(ValueError):
    """The requested URL was not recorded in an offline archive."""


class SourceReader(Protocol):
    async def get(self, url: str, params: dict | None = None) -> Response: ...


def retry_delay(header: str | None, attempt: int) -> float:
    if header:
        if header.isdecimal():
            return float(header)
        try:
            return max(0, (parsedate_to_datetime(header) - datetime.now(UTC)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            pass
    return 0.5 * 2**attempt


class Reader:
    def __init__(self, client: httpx.AsyncClient, archive: Path | None = None):
        self.client = client
        self.archive = archive
        if archive:
            archive.mkdir(parents=True, exist_ok=True)

    async def get(self, url: str, params: dict | None = None) -> Response:
        for attempt in range(3):
            try:
                async with self.client.stream(
                    "GET", url, params=params, follow_redirects=False
                ) as r:
                    if r.status_code not in {429, 500, 502, 503, 504} or attempt == 2:
                        r.raise_for_status()
                        return await self._read(r)
                    delay = retry_delay(r.headers.get("retry-after"), attempt)
                    if delay > 30:
                        r.raise_for_status()
            except httpx.ConnectError as error:
                # Check local DNS only on this handshake failure. Never retry over HTTP.
                if "WRONG_VERSION_NUMBER" not in str(error):
                    raise
                host = httpx.URL(url).host
                try:
                    canonical, _, _ = await asyncio.to_thread(socket.gethostbyname_ex, host)
                except OSError:
                    canonical = host
                detail = f"TLS handshake failed for {host}"
                if canonical.lower().rstrip(".") != host.lower().rstrip("."):
                    detail += f". Local DNS resolves it to {canonical}"
                if canonical.lower().startswith("walledgarden."):
                    detail += ". The network appears to be filtering this domain"
                else:
                    detail += ". Check DNS, network filtering and HTTPS proxy settings"
                raise httpx.ConnectError(f"{detail} ({error})", request=error.request) from error
            except (httpx.TimeoutException, httpx.ReadError):
                if attempt == 2:
                    raise
                delay = retry_delay(None, attempt)
            await asyncio.sleep(delay)
        raise AssertionError("unreachable")

    async def _read(self, r: httpx.Response) -> Response:
        body = bytearray()
        async for chunk in r.aiter_bytes():
            if len(body) + len(chunk) > 32 * 1024 * 1024:
                raise ValueError("Exceeded 32 MiB response limit")
            body.extend(chunk)
        source = Source(
            url=str(r.url),
            observed_at=datetime.now(UTC).isoformat(),
            sha256=hashlib.sha256(body).hexdigest(),
            status=r.status_code,
        )
        if self.archive:
            await asyncio.to_thread(self._save, source, body)
        return Response(source, bytes(body))

    def _save(self, source: Source, body: bytearray) -> None:
        save_capture(self.archive, body, source.sha256)
        with (self.archive / "sources.jsonl").open("a", encoding="utf-8") as log:
            log.write(source.model_dump_json() + "\n")
