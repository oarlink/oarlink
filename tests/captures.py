"""The recorded sessions in tests/data."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from oarlink.sources.replay import read_ftms, read_smartrow

DATA = Path(__file__).resolve().parent / "data"
SMARTROW_SNIFF2 = DATA / "smartrow_sniff2.log"
COMMODULE = DATA / "commodule_2026-12-09.log"


def smartrow(path: Path = SMARTROW_SNIFF2) -> Iterator[tuple[float, bytes]]:
    return read_smartrow(path)


def commodule(path: Path = COMMODULE) -> Iterator[tuple[float, bytes]]:
    return read_ftms(path)
