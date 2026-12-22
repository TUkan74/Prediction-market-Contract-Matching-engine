import asyncio
import hashlib
import json

import httpx
import pytest

from connectors.__main__ import main
from connectors.kalshi import BASE, Kalshi
from connectors.replay import Replay


def test_replay_validates_body_and_filters(tmp_path):
    body = b'{"events":[]}'
    digest = hashlib.sha256(body).hexdigest()
    url = "https://example.org/events"
    record = {
        "url": url + "?cursor=a%2Bb&version=v2",
        "sha256": digest,
        "observed_at": "2026-01-02T03:04:05Z",
        "status": 200,
    }
    (tmp_path / "sources.jsonl").write_text(json.dumps(record))
    path = tmp_path / digest
    path.write_bytes(body)
    replay = Replay(tmp_path)
    params = {"version": "v2", "cursor": "a+b"}
    result = asyncio.run(replay.get(url, params))
    assert result.source.observed_at == record["observed_at"]
    assert result.body == body
    with pytest.raises(ValueError, match="Missing offline"):
        asyncio.run(replay.get(url, {"version": "v1"}))
    path.write_bytes(b"edited")
    with pytest.raises(ValueError, match="Invalid offline"):
        asyncio.run(replay.get(url, params))


def test_old_probe_keeps_missing_enrichment_explicit(tmp_path, monkeypatch):
    def no_network(*args, **kwargs):
        pytest.fail("Replay must never create a live client")

    monkeypatch.setattr(httpx, "AsyncClient", no_network)
    body = json.dumps(
        {
            "id": "1",
            "version": "v2",
            "question": "Q",
            "description": "Original",
            "outcomes": ["A", "B"],
            "positionIds": ["1", "2"],
        }
    ).encode()
    meta = {
        "url": "https://gamma-api.polymarket.com/markets/1",
        "bytes": len(body),
        "observed_at": "2026-01-01T00:00:00Z",
        "status": 200,
    }
    (tmp_path / "probe.body").write_bytes(body)
    (tmp_path / "probe.request.json").write_text(json.dumps(meta))
    out = tmp_path / "result.json"
    args = [
        "polymarket-v2",
        "--replay",
        str(tmp_path),
        "--output",
        str(out),
        "get",
        "1",
        "--strict",
    ]
    assert main(args) == 2
    result = json.loads(out.read_bytes())
    assert result["primary"] == "Original"
    assert result["clarification_status"] == "unavailable"
    assert "Missing offline capture" in result["issues"]["clarifications/market"]


def test_historical_replay_without_initial_404(tmp_path):
    body = json.dumps(
        {
            "market": {
                "ticker": "T",
                "event_ticker": "E",
                "title": "Question",
                "rules_primary": "Terms",
            }
        }
    ).encode()
    digest = hashlib.sha256(body).hexdigest()
    url = f"{BASE}/historical/markets/T"
    record = {"url": url, "sha256": digest, "observed_at": "2026-01-02T03:04:05Z", "status": 200}
    (tmp_path / "sources.jsonl").write_text(json.dumps(record))
    (tmp_path / digest).write_bytes(body)
    result = asyncio.run(Kalshi(Replay(tmp_path)).get_contract("T"))
    assert result.primary == "Terms"
    assert result.sources["market"].url == url
