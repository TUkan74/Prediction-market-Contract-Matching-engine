import asyncio
from io import BytesIO

import httpx
from pypdf import PdfWriter

from connectors.documents import Documents
from connectors.http import Reader
from connectors.models import Contract


def test_bad_pdf_and_external_url_are_visible():
    calls = []

    def serve(r):
        calls.append(str(r.url))
        return httpx.Response(200, content=b"<html>not a PDF</html>")

    async def run():
        snapshot = example("https://assets.kalshi.com.evil.example/test.pdf")
        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
            docs = Documents(Reader(client))
            await docs.attach(snapshot, "contract_url")
            assert "Unapproved" in snapshot.issues["contract_url"]
            snapshot = example("https://assets.kalshi.com/test.pdf")
            await docs.attach(snapshot, "contract_url")
            assert "PDF extraction failed" in snapshot.issues["contract_url"]
            assert "contract_url" in snapshot.sources

    asyncio.run(run())
    assert calls == ["https://assets.kalshi.com/test.pdf"]


def example(url):
    return Contract(
        venue="kalshi",
        market_id="A",
        question="?",
        primary="Text",
        outcomes=[],
        terms={},
        settlement={},
        clarification_status="unsupported",
        series={"contract_url": url},
    )


def test_blank_page_kept_and_identical_urls_downloaded_once():
    buf = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.write(buf)
    calls = []

    def serve(r):
        calls.append(r)
        return httpx.Response(200, content=buf.getvalue())

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
            docs = Documents(Reader(client))
            snapshots = [example("https://assets.kalshi.com/x.pdf") for _ in range(2)]
            await asyncio.gather(*(docs.attach(c, "contract_url") for c in snapshots))
            for c in snapshots:
                assert c.documents[0].pages == [""]
                assert "contract_url" in c.issues

    asyncio.run(run())
    assert len(calls) == 1
