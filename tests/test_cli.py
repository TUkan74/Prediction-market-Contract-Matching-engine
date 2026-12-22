import json

from connectors import __main__ as cli
from connectors.models import Contract


def test_strict_writes_evidence_even_when_unsupported(monkeypatch, tmp_path):
    async def collect(args):
        return Contract(
            venue="kalshi",
            market_id=args.market_id,
            question="20 °C?",
            primary="Test",
            terms={},
            settlement={},
            outcomes=[],
            clarification_status="unsupported",
        )

    monkeypatch.setattr(cli, "collect", collect)
    path = tmp_path / "example.json"
    args = ["kalshi", "--output", str(path), "get", "EXAMPLE", "--strict"]
    assert cli.main(args) == 2
    assert json.loads(path.read_bytes())["question"] == "20 °C?"
    assert cli.main(args) == 1


def test_wrong_archive_venue(capsys):
    assert cli.main(["polymarket-v2", "discover", "--historical"]) == 1
    assert "requires kalshi" in capsys.readouterr().err
