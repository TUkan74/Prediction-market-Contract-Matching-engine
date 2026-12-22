"""Replay captured GETs without opening a network client or changing observation times."""

import asyncio
import hashlib
import json
import re
from pathlib import Path

import httpx

from .http import MissingCapture, Response
from .models import Source


def key(url: str, params: dict | None = None) -> str:
    request = httpx.URL(url, params=params) if params is not None else httpx.URL(url)
    return str(request.copy_with(params=sorted(request.params.multi_items())))


class Replay:
    def __init__(self, directory: Path):
        self.index: dict[str, tuple[Source, Path]] = {}
        log = directory / "sources.jsonl"
        if log.is_file():
            with log.open(encoding="utf-8") as lines:
                for line in lines:
                    source = Source.model_validate_json(line)
                    if not re.fullmatch("[0-9a-f]{64}", source.sha256):
                        raise ValueError("Invalid archive digest")
                    self.index[key(source.url)] = source, directory / source.sha256
        else:
            # The original feasibility probe saved pairs without a hash manifest.
            for meta in sorted(directory.glob("*.request.json")):
                row = json.loads(meta.read_bytes())
                if row.get("status") != 200:
                    continue
                path = meta.with_suffix("").with_suffix(".body")
                body = path.read_bytes()
                if len(body) != row["bytes"]:
                    raise ValueError(f"Truncated capture {path.name}")
                source = Source.model_validate({**row, "sha256": hashlib.sha256(body).hexdigest()})
                self.index[key(source.url)] = source, path
        if not self.index:
            raise ValueError(f"No recorded responses in {directory}")

    async def get(self, url: str, params: dict | None = None) -> Response:
        target = key(url, params)
        if target not in self.index:
            raise MissingCapture(f"Missing offline capture for {target}")
        source, path = self.index[target]
        try:
            body = await asyncio.to_thread(path.read_bytes)
        except OSError as error:
            raise ValueError(f"Cannot read offline capture for {target}") from error
        if source.status != 200 or hashlib.sha256(body).hexdigest() != source.sha256:
            raise ValueError(f"Invalid offline capture for {target}")
        return Response(source, body)
