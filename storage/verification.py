"""Read-only reconciliation. Pause imports to get a stable filesystem boundary."""

from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import Engine, text

from .archive import Archive, Object


@dataclass
class Report:
    verified: int = 0
    missing: list[str] = field(default_factory=list)
    corrupt: dict[str, str] = field(default_factory=dict)
    orphans: list[str] = field(default_factory=list)
    unexpected: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not (self.missing or self.corrupt or self.orphans or self.unexpected)


def _entries(path: Path) -> list[Path]:
    if not path.exists():
        return []
    return sorted(path.iterdir())


def verify(engine: Engine, archive: Archive) -> Report:
    report = Report()
    base = archive.root / "sha256"
    staging = archive.root / "staging"
    if base.is_symlink() or staging.is_symlink():
        raise ValueError("Unexpected symlink in evidence root")
    report.unexpected.extend(f"staging/{path.name}" for path in _entries(staging))
    prefixes = {f"{i:02x}" for i in range(256)}
    shards = {}
    for path in _entries(base):
        if path.name in prefixes and not path.is_symlink() and path.is_dir():
            shards[path.name] = path
        else:
            report.unexpected.append(path.name)

    # Reconcile a shard at a time. Close the transaction before hashing files.
    with engine.connect() as conn:
        registered = conn.scalars(
            text("SELECT DISTINCT left(sha256, 2) FROM evidence_object")
        ).all()
    for prefix in sorted(set(registered) | shards.keys()):
        with engine.connect() as conn:
            objects = conn.execute(
                text("""
                    SELECT sha256, byte_length,
                           EXISTS (SELECT 1 FROM "fetch" WHERE body_sha256 = sha256) AS referenced
                    FROM evidence_object WHERE sha256 LIKE :pattern ORDER BY sha256
                """),
                {"pattern": prefix + "%"},
            ).all()
        known = set()
        for digest, length, referenced in objects:
            known.add(digest)
            if not referenced:
                report.orphans.append(digest)
            try:
                archive.verify(Object(digest, length))
            except FileNotFoundError:
                report.missing.append(digest)
            except (ValueError, OSError) as error:
                report.corrupt[digest] = str(error)
            else:
                report.verified += 1
        if prefix in shards:
            for path in _entries(shards[prefix]):
                if path.name in known:
                    continue
                try:
                    valid = archive.path(path.name) == path and path.is_file()
                except ValueError:
                    valid = False
                if valid:
                    report.orphans.append(path.name)
                else:
                    report.unexpected.append(str(path.relative_to(base)))
    return report
