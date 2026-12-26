"""Offline publication and verification of Phase 1 captures."""

import argparse
import base64
import json
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from uuid import UUID

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from .archive import Archive
from .config import evidence_root
from .database import database, upgrade
from .importer import import_manifest
from .repository import fetch, read_body, stats
from .verification import verify


def _encode(value: object) -> str:
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    raise TypeError(type(value).__name__)


def _run(engine: Engine, args: argparse.Namespace) -> tuple[dict, int]:
    if args.command == "upgrade":
        upgrade(engine)
        return {"upgraded": True}, 0
    if args.command == "stats":
        return stats(engine), 0
    archive = Archive(evidence_root())
    if args.command == "import":
        return asdict(import_manifest(engine, archive, args.directory)), 0
    if args.command == "verify":
        report = verify(engine, archive)
        return {"ok": report.ok, **asdict(report)}, 0 if report.ok else 2
    if args.command == "body":
        body = read_body(engine, archive, args.digest)
        return {"body_sha256": args.digest, "body_base64": body}, 0
    result = fetch(engine, archive, args.fetch_id)
    return {**result.metadata, "body_base64": result.body}, 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("upgrade", help="Apply packaged database migrations")
    commands.add_parser("import", help="Publish a frozen capture").add_argument(
        "directory", type=Path
    )
    commands.add_parser("stats", help="Show committed counts")
    commands.add_parser("verify", help="Check all objects and report orphans")
    commands.add_parser("fetch", help="Retrieve a historical fetch").add_argument(
        "fetch_id", type=int
    )
    commands.add_parser("body", help="Retrieve a registered body").add_argument("digest")
    args = parser.parse_args(argv)
    try:
        engine = database()
        try:
            result, code = _run(engine, args)
        finally:
            engine.dispose()
    except (ValueError, OSError, LookupError, SQLAlchemyError) as error:
        print(f"storage: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, default=_encode))
    return code


if __name__ == "__main__":
    sys.exit(main())
