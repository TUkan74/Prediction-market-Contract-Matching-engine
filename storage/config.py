"""Explicit environment configuration for local storage."""

import os
from pathlib import Path


def required(name: str) -> str:
    value = os.environ.get(name, "")
    if not value.strip():
        raise ValueError(f"Set {name} before using storage")
    return value


def evidence_root() -> Path:
    return Path(required("STORAGE_EVIDENCE_ROOT")).expanduser().resolve()
