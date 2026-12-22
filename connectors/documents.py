"""Retrieve only first-party Kalshi PDFs. Preserve page order, including empty pages."""

import asyncio
from io import BytesIO

import httpx
from pypdf import PdfReader

from .http import SourceReader
from .models import Contract, Document


def extract_pages(body: bytes) -> list[str]:
    if not body.startswith(b"%PDF-"):
        raise ValueError("Expected a PDF response")
    reader = PdfReader(BytesIO(body))
    return [page.extract_text() for page in reader.pages]


class Documents:
    """Share successful extractions within one collection run."""

    def __init__(self, reader: SourceReader):
        self.reader = reader
        self.cache: dict[str, Document] = {}
        self.locks: dict[str, asyncio.Lock] = {}

    async def attach(self, snapshot: Contract, kind: str) -> None:
        url = (snapshot.series or {}).get(kind)
        if not isinstance(url, str) or not url:
            snapshot.issues[kind] = "Series has no document link"
            return
        try:
            address = httpx.URL(url)
            if (
                address.scheme != "https"
                or address.host != "assets.kalshi.com"
                or address.port is not None
                or address.userinfo
            ):
                raise ValueError("Unapproved document origin")
            async with self.locks.setdefault(url, asyncio.Lock()):
                if url not in self.cache:
                    response = await self.reader.get(url)
                    snapshot.sources[kind] = response.source
                    try:
                        pages = await asyncio.to_thread(extract_pages, response.body)
                    except Exception as error:
                        # PDF parsers can raise several exception types on malformed files.
                        raise ValueError(f"PDF extraction failed: {error}") from error
                    self.cache[url] = Document(kind=kind, source=response.source, pages=pages)
                doc = self.cache[url].model_copy(update={"kind": kind})
            snapshot.sources[kind] = doc.source
            snapshot.documents.append(doc)
            if not doc.pages or any(not page.strip() for page in doc.pages):
                snapshot.issues[kind] = "At least one page has no extracted text. Review original."
        except (ValueError, httpx.HTTPError, httpx.InvalidURL) as error:
            snapshot.issues[kind] = str(error)
