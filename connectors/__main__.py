"""Inspect a single page or contract as JSON."""

import argparse
import asyncio
import sys
from pathlib import Path

import httpx

from .http import Reader
from .kalshi import Kalshi
from .models import Contract
from .polymarket import Polymarket


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("venue", choices=["kalshi", "polymarket-v1", "polymarket-v2"])
    cli.add_argument(
        "--archive", type=Path, help="directory for original bodies and source metadata"
    )
    cli.add_argument("--output", type=Path, help="write JSON to a new UTF-8 file")
    actions = cli.add_subparsers(dest="action", required=True)
    discover = actions.add_parser("discover", help="one page of market identifiers")
    discover.add_argument("--cursor")
    scope = discover.add_mutually_exclusive_group()
    scope.add_argument("--closed", action="store_true", help="list closed events")
    scope.add_argument("--historical", action="store_true", help="Kalshi historical markets")
    get = actions.add_parser("get", help="collect a contract and its evidence")
    get.add_argument("market_id")
    get.add_argument("--event-id", help="parent from discovery")
    get.add_argument("--strict", action="store_true", help="exit 2 for incomplete evidence")
    return cli


async def collect(args):
    async with httpx.AsyncClient(
        timeout=20, headers={"User-Agent": "ContractResearch/0.1"}
    ) as client:
        reader = Reader(client, args.archive)
        if args.venue == "kalshi":
            connector = Kalshi(reader)
        else:
            connector = Polymarket(reader, "v2" if args.venue.endswith("v2") else "v1")
        if args.action == "get":
            return await connector.get_contract(args.market_id, event_id=args.event_id)
        if args.historical:
            if not isinstance(connector, Kalshi):
                raise ValueError("--historical requires kalshi")
            return await connector.historical(args.cursor)
        return await connector.discover(args.cursor, closed=args.closed)


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        result = asyncio.run(collect(args))
        payload = result.model_dump_json(indent=2) + "\n"
        if args.output:
            with args.output.open("x", encoding="utf-8") as file:
                file.write(payload)
        else:
            sys.stdout.buffer.write(payload.encode("utf-8"))
        if isinstance(result, Contract):
            print(
                f"Clarifications {result.clarification_status}, issues {len(result.issues)}",
                file=sys.stderr,
            )
            if args.strict and (
                result.issues or result.clarification_status not in {"present", "empty"}
            ):
                return 2
    except (httpx.HTTPError, OSError, TypeError, ValueError, KeyError) as error:
        print(f"Collection failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
